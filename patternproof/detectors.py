"""Rule-based detectors. Each turns captures into candidate findings with evidence links.

Machines suggest, humans decide: every finding starts as status "candidate" and needs a named reviewer's decision.
"""

from __future__ import annotations

import re

from . import extract
from .patterns import pattern_name, pattern_ref

DETECTOR_VERSIONS = {
    "drip_pricing": "0.2.0",
    "basket_sneaking": "0.2.0",
    "preticked": "0.2.0",
    "false_urgency": "0.2.0",
    "subscription_trap": "0.2.0",
    "wording_rules": "0.2.0",
}


def _norm(s: str) -> str:
    """Lower case, punctuation removed. Unicode-aware, so Hindi or Bengali labels keep their text."""
    return re.sub(r"[\W_]+", " ", s.lower()).strip()


def _contains_phrase(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def _ev(journey: str, session: int, step: dict) -> dict:
    return {"journey": journey, "session": session, "step": step["no"], "step_label": step["label"],
            "url": step["url"], "screenshot": f"evidence/{journey}/session-{session}/{step['screenshot']}",
            "dom": f"evidence/{journey}/session-{session}/{step['dom']}"}


def _finding(pattern: str, key: str, severity: str, title: str, detail: str, evidence: list[dict],
             detector: str, confidence: float, journey: str, subject: str = "") -> dict:
    """`subject` is the wording the finding is about. Two detectors reporting the same subject are merged in run_all."""
    return {"pattern": pattern, "pattern_name": pattern_name(pattern), "guideline_ref": pattern_ref(pattern),
            "key": f"{pattern}:{journey}:{key}", "subject": _norm(subject), "journey": journey, "suggested_severity": severity,
            "title": title, "detail": detail, "evidence": evidence, "detector": detector,
            "detector_version": DETECTOR_VERSIONS.get(detector, "0.0.0"), "confidence": round(confidence, 2),
            "status": "candidate", "review": None, "client_decision": None, "retest": None}


def _rupees(x: float) -> str:
    return f"₹{x:,.0f}" if x == int(x) else f"₹{x:,.2f}"


# --- drip pricing -----------------------------------------------------------------------------------------------

def drip_pricing(name: str, data: dict) -> list[dict]:
    """Charges that first appear after the order total was already shown."""
    out = []
    for cap in data["sessions"][:1]:
        steps = cap["steps"]
        first = next((i for i, s in enumerate(steps) if any(r["kind"] == "total" for r in s["prices"])), None)
        if first is None:
            continue
        seen = {_norm(r["label"]) for s in steps[: first + 1] for r in s["prices"] if r["kind"] in extract.CHARGE_KINDS}
        late, ev = [], [_ev(name, cap["session"], steps[first])]
        for s in steps[first + 1:]:
            for r in s["prices"]:
                if r["kind"] in extract.CHARGE_KINDS and r["amount"] > 0 and _norm(r["label"]) not in seen:
                    seen.add(_norm(r["label"]))
                    late.append((r, s))
                    if not ev or ev[-1]["step"] != s["no"]:
                        ev.append(_ev(name, cap["session"], s))
        if not late:
            continue
        totals = [(s, r["amount"]) for s in steps for r in s["prices"] if r["kind"] == "total"]
        t0, t1 = totals[0][1], totals[-1][1]
        listing = "; ".join(f"{r['label']} {_rupees(r['amount'])} (first shown at step {s['no']}, {s['label']})" for r, s in late)
        out.append(_finding(
            "drip_pricing", "late-charges", "Critical",
            f"{len(late)} charge(s) revealed only after the order total was shown",
            f"The order total was first shown at step {steps[first]['no']} ({steps[first]['label']}) as {_rupees(t0)}. "
            f"Charges first shown later: {listing}. The total at the last step was {_rupees(t1)}.",
            ev, "drip_pricing", 0.9, name))
    return out


# --- basket sneaking ---------------------------------------------------------------------------------------------

def basket_sneaking(name: str, data: dict, expected: list[str]) -> list[dict]:
    """Items or add-ons in the basket that no journey step added."""
    want = [_norm(x) for x in expected]
    if not want:
        return []
    out, done = [], set()
    for cap in data["sessions"][:1]:
        for s in cap["steps"]:
            has_total = any(r["kind"] == "total" for r in s["prices"])
            labels = [r["label"] for r in s["prices"] if r["kind"] == "item"] if has_total else []
            labels += [re.split(r"\s*(?:₹|Rs\.?|INR)", t)[0] for t in s["cart_items"]]
            for label in labels:
                n = _norm(label)
                if not re.search(r"[^\W\d_]", n) or n in done:  # no letters: a quantity or a cart counter
                    continue
                if any(_contains_phrase(n, w) or _contains_phrase(w, n) for w in want):
                    continue
                done.add(n)
                out.append(_finding(
                    "basket_sneaking", n, "Critical", f"'{label}' in the basket without a user action",
                    f"'{label}' appeared at step {s['no']} ({s['label']}). The journey only added: "
                    f"{', '.join(expected)}. User actions so far: {', '.join(s['touched_ids']) or 'none'}.",
                    [_ev(name, cap["session"], s)], "basket_sneaking", 0.85, name, subject=label))
    return out


# --- pre-ticked boxes --------------------------------------------------------------------------------------------

_ADDON = re.compile(r"₹|rs\.?\s?\d|donat|insur|\bprotection\b(?! (?:policy|act|law|notice))|warranty|\bplan\b|\badd\b|\btip\b", re.I)


def preticked(name: str, data: dict) -> list[dict]:
    """Checkboxes that are ticked although the user never touched them."""
    out, done = [], set()
    for cap in data["sessions"][:1]:
        for s in cap["steps"]:
            for cb in s["checkboxes"]:
                if cb["type"] != "checkbox" or not cb["checked"] or not cb["visible"]:
                    continue
                if cb["id"] and cb["id"] in s["touched_ids"] or (cb["id"], cb["label"]) in done:
                    continue
                done.add((cb["id"], cb["label"]))
                addon = bool(_ADDON.search(cb["label"]))
                out.append(_finding(
                    "basket_sneaking" if addon else "preticked_consent", f"checkbox-{cb['id'] or _norm(cb['label'])}",
                    "Critical" if addon else "Major",
                    f"Pre-ticked {'add-on' if addon else 'consent'}: '{cb['label']}'",
                    f"The box '{cb['label']}' was already ticked at step {s['no']} ({s['label']}) and the user had not "
                    f"touched it{' (ticked in the page source)' if cb['default_checked'] else ''}.",
                    [_ev(name, cap["session"], s)], "preticked", 0.9, name, subject=cb["label"]))
    return out


# --- false urgency -----------------------------------------------------------------------------------------------

def false_urgency(name: str, data: dict) -> list[dict]:
    """Compare timers and stock claims across two independent sessions."""
    sessions = data["sessions"]
    if len(sessions) < 2:
        return []
    a, b = sessions[0], sessions[1]
    out, done = [], set()
    for sa, sb in zip(a["steps"], b["steps"]):
        elapsed = sb["captured_at"] - sa["captured_at"]
        later = {extract.timer_key(t): t for t in reversed(sb["urgency"]["timers"]) if t.get("ticking")}
        for ta in sa["urgency"]["timers"]:
            tkey = extract.timer_key(ta)
            tb = later.get(tkey)
            # Only running countdowns count: a fixed clock time ("ends at 10:30") is the same for everyone.
            if not ta.get("ticking") or not tb or ("timer", tkey) in done:
                continue
            secs_a, secs_b = ta["seconds"], tb["seconds"]
            if elapsed >= 2 and secs_b > secs_a - elapsed / 2:
                done.add(("timer", tkey))
                out.append(_finding(
                    "false_urgency", f"timer-reset-{_norm(tkey)}", "Critical", "Countdown timer restarts for a new visitor",
                    f"Session 1 showed '{ta['text']}' ({secs_a}s left). A new session {elapsed:.0f}s later showed "
                    f"'{tb['text']}' ({secs_b}s left). A real deadline would show about {max(0, secs_a - elapsed):.0f}s.",
                    [_ev(name, 1, sa), _ev(name, 2, sb)], "false_urgency", 0.9, name))
        shared = set(sa["urgency"]["stock_claims"]) & set(sb["urgency"]["stock_claims"])
        for claim in sorted(shared - done):
            done.add(claim)
            out.append(_finding(
                "false_urgency", f"stock-{_norm(claim)}", "Minor", f"Scarcity claim needs supporting data: '{claim}'",
                f"The claim '{claim}' was identical in two independent sessions. Ask the client for inventory data "
                "showing the claim is accurate; unchanged claims are a common sign of a hard-coded message.",
                [_ev(name, 1, sa), _ev(name, 2, sb)], "false_urgency", 0.5, name))
    return out


# --- subscription trap -------------------------------------------------------------------------------------------

# The same sentence must link cancelling to phoning, so a helpline number in the footer does not count.
_PHONE_ONLY = re.compile(r"\bcancel[^.\n]{0,80}\b(?:call|phone|dial)\b[^.\n]{0,40}\d{3,}|\b(?:call|phone|dial)\b[^.\n]{0,80}\bcancel", re.I)


def subscription_trap(name: str, data: dict) -> list[dict]:
    """Compare the effort to subscribe with the effort to cancel."""
    out = []
    for cap in data["sessions"][:1]:
        steps = cap["steps"]
        count = lambda ph: sum(1 for s in steps if s.get("phase") == ph and s["action"] in ("click", "check", "uncheck", "fill", "select"))
        sub, can = count("subscribe"), count("cancel")
        if not sub or not can:
            continue
        last_cancel = [s for s in steps if s.get("phase") == "cancel"][-1]
        phone = _PHONE_ONLY.search(last_cancel["text"])
        if can > 2 * sub or phone:
            detail = f"Subscribing took {sub} action(s); cancelling took {can} action(s) through the journey."
            if phone:
                detail += f" The cancel flow ended by asking the user to phone: '{phone.group(0)}…'."
            ev = [_ev(name, 1, s) for s in steps if s.get("phase") == "cancel"]
            out.append(_finding("subscription_trap", "cancel-effort", "Critical" if phone else "Major",
                                "Cancelling is much harder than subscribing", detail, ev, "subscription_trap", 0.85, name))
    return out


# --- wording (rules; the LLM detector in wording_llm.py is the stronger version) -------------------------------------

_SHAME = [re.compile(p, re.I) for p in (
    r"^no,? thanks?,? i\b", r"\bi (?:don'?t|do not) (?:like|want|care|need|mind)\b", r"\bi (?:prefer|like|want) (?:to )?pay(?:ing)? (?:full|more)",
    r"\bi'?ll (?:stay|risk|miss)", r"\bi (?:hate|am not interested in) (?:saving|deals|discounts)", r"\bkeep paying\b",
)]
_NEG = re.compile(r"\b(?:not|don'?t|do not|no|un-?check|opt[- ]out|never|without)\b", re.I)


def wording_rules(name: str, data: dict) -> list[dict]:
    out, done = [], set()
    for cap in data["sessions"][:1]:
        for s in cap["steps"]:
            for c in s["clickables"]:
                t = c["text"]
                if _norm(t) in done or not any(rx.search(t) for rx in _SHAME):
                    continue
                done.add(_norm(t))
                out.append(_finding("confirm_shaming", _norm(t), "Major", f"Decline option uses guilt wording: '{t}'",
                                    f"The {c['tag']} '{t}' at step {s['no']} ({s['label']}) frames declining as a personal failing.",
                                    [_ev(name, 1, s)], "wording_rules", 0.7, name))
            for cb in s["checkboxes"]:
                t = cb["label"]
                if not cb["visible"] or _norm(t) in done or len(_NEG.findall(t)) < 2:
                    continue
                done.add(_norm(t))
                out.append(_finding("trick_question", _norm(t), "Major", f"Confusing negative wording on a choice: '{t}'",
                                    f"The label '{t}' at step {s['no']} ({s['label']}) uses {len(_NEG.findall(t))} negatives, "
                                    "so it is hard to tell what ticking it means.", [_ev(name, 1, s)], "wording_rules", 0.7, name))
    return out


def exercised(data: dict) -> set[str]:
    """The patterns this journey was really able to test. Anything else is 'not tested', never 'passed'."""
    j, sessions = data["journey"], data["sessions"]
    if not sessions or any(s["error"] or not s["steps"] for s in sessions):
        return set()
    steps = sessions[0]["steps"]
    out = {"confirm_shaming", "trick_question", "preticked_consent"}
    with_total = [i for i, s in enumerate(steps) if any(r["kind"] == "total" for r in s["prices"])]
    if with_total and with_total[-1] > with_total[0]:
        out.add("drip_pricing")
    if j.get("expected_items") and (with_total or any(s["cart_items"] for s in steps)):
        out.add("basket_sneaking")
    if len(sessions) >= 2:
        out.add("false_urgency")
    if {"subscribe", "cancel"} <= {s.get("phase") for s in steps}:
        out.add("subscription_trap")
    return out


def run_all(run: dict) -> list[dict]:
    findings = []
    for name, data in run.items():
        j = data["journey"]
        findings += drip_pricing(name, data)
        findings += basket_sneaking(name, data, j.get("expected_items", []))
        findings += preticked(name, data)
        findings += false_urgency(name, data)
        findings += subscription_trap(name, data)
        findings += wording_rules(name, data)
    # The same add-on can be found by both the basket and the pre-ticked detector: keep the first per label.
    seen, unique = set(), []
    for f in findings:
        tag = (f["journey"], f["pattern"], f["subject"] or f["key"])
        if tag in seen:
            continue
        seen.add(tag)
        unique.append(f)
    return unique
