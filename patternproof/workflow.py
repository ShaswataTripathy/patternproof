"""Findings lifecycle: detect -> reviewer decision -> client decision -> re-test -> certificate gate. Every change is audit-logged."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import METHODOLOGY_VERSION, capture, detectors, ledger
from .patterns import GUIDELINE_PATTERNS, SEVERITIES, pattern_name

FINDINGS = "findings.json"
AUDIT_LOG = "audit_log.jsonl"
BLOCKING = ("Critical", "Major")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def audit(run_dir: Path, actor: str, action: str, obj: str, before=None, after=None) -> None:
    entry = {"at": now(), "actor": actor, "action": action, "object": obj, "before": before, "after": after}
    with (run_dir / AUDIT_LOG).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load(run_dir: Path) -> dict:
    return json.loads((run_dir / FINDINGS).read_text(encoding="utf-8"))


def save(run_dir: Path, doc: dict) -> None:
    p = run_dir / FINDINGS
    ledger.write_text(p, json.dumps(doc, indent=1, ensure_ascii=False))
    ledger.append(run_dir, [p, run_dir / AUDIT_LOG])


def severity(f: dict) -> str:
    return (f.get("review") or {}).get("severity") or f["suggested_severity"]


def _required(value: str, what: str) -> str:
    if not (value or "").strip():
        raise ValueError(f"{what} is required")
    return value.strip()


def detect(run_dir: Path, use_llm: bool = False) -> tuple[dict, list[str]]:
    if (run_dir / FINDINGS).exists():
        old = load(run_dir)
        if old.get("manual_checks") or any(f["status"] != "candidate" for f in old["findings"]):
            raise ValueError(f"{run_dir.name} already has reviewer decisions; detecting again would erase them. Capture a new run instead.")
    run = capture.load_run(run_dir)
    found = detectors.run_all(run)
    warnings = []
    versions = dict(detectors.DETECTOR_VERSIONS)
    if use_llm:
        from . import wording_llm
        llm, warn = wording_llm.classify(run)
        if warn:
            warnings.append(warn)
        else:
            versions["wording_llm"] = f"{wording_llm.VERSION} ({wording_llm.MODEL})"
        have = {(f["journey"], f["key"]) for f in found}
        found += [f for f in llm if (f["journey"], f["key"]) not in have]
    order = {"Critical": 0, "Major": 1, "Minor": 2}
    found.sort(key=lambda f: (order[f["suggested_severity"]], f["journey"], f["pattern"]))
    for i, f in enumerate(found, 1):
        f["id"] = f"F-{i:03d}"
    errors = [f"{name}: {s['error']}" for name, data in run.items() for s in data["sessions"] if s["error"]]
    tested = {name: sorted(detectors.exercised(data)) for name, data in run.items()}
    doc = {"run": run_dir.name, "methodology_version": METHODOLOGY_VERSION, "detector_versions": versions,
           "detected_at": now(), "capture_errors": errors, "tested": tested, "manual_checks": {},
           "retests": [], "warnings": warnings, "findings": found}
    audit(run_dir, "system", "detect", run_dir.name, None, {"candidates": len(found)})
    save(run_dir, doc)
    return doc, warnings


def _get(doc: dict, fid: str) -> dict:
    for f in doc["findings"]:
        if f["id"] == fid:
            return f
    raise ValueError(f"no finding {fid} in this run")


def review(run_dir: Path, fid: str, accept: bool, reason: str, reviewer: str, sev: str | None = None) -> dict:
    reason, reviewer = _required(reason, "a reason"), _required(reviewer, "a reviewer name")
    doc = load(run_dir)
    f = _get(doc, fid)
    before = {"status": f["status"], "review": f["review"]}
    f["review"] = {"decision": "accept" if accept else "reject", "reviewer": reviewer, "reason": reason,
                   "severity": sev or f["suggested_severity"], "decided_at": now()}
    f["status"] = "accepted" if accept else "rejected"
    f["client_decision"] = f["retest"] = None  # they answered the earlier review; the audit log keeps them
    audit(run_dir, reviewer, "review", fid, before, {"status": f["status"], "review": f["review"]})
    save(run_dir, doc)
    return f


def client_decide(run_dir: Path, fid: str, decision: str, reason: str, user: str) -> dict:
    """decision: 'fixed' (needs a re-test) or 'accepted' (client keeps it, with a written reason; blocks if Critical or Major)."""
    if decision not in ("fixed", "accepted"):
        raise ValueError("decision must be 'fixed' or 'accepted'")
    user = _required(user, "the client's name")
    if decision == "accepted":
        _required(reason, "a written reason for keeping an observation")
    doc = load(run_dir)
    f = _get(doc, fid)
    if f["status"] != "accepted":
        raise ValueError(f"{fid} is {f['status']}; only reviewer-accepted observations go to the client")
    before = f["client_decision"]
    f["client_decision"] = {"decision": decision, "by": user, "reason": reason, "decided_at": now()}
    f["retest"] = None  # a new decision needs a new re-test
    audit(run_dir, user, "client_decision", fid, before, f["client_decision"])
    save(run_dir, doc)
    return f


def _next_id(doc: dict) -> str:
    return f"F-{max((int(f['id'].split('-')[1]) for f in doc['findings']), default=0) + 1:03d}"


def manual_check(run_dir: Path, pattern: str, result: str, reason: str, reviewer: str, sev: str = "Major",
                 where: str = "") -> dict:
    """Record a person's check of one Guidelines pattern. 'found' also adds a confirmed observation."""
    if pattern not in GUIDELINE_PATTERNS:
        raise ValueError(f"unknown pattern {pattern!r}; choose from {', '.join(GUIDELINE_PATTERNS)}")
    if result not in ("none", "found"):
        raise ValueError("result must be 'none' or 'found'")
    if sev not in SEVERITIES:
        raise ValueError(f"severity must be one of {', '.join(SEVERITIES)}")
    reason, reviewer = _required(reason, "a note of what was checked"), _required(reviewer, "a reviewer name")
    doc = load(run_dir)
    checks = doc.setdefault("manual_checks", {})
    before = checks.get(pattern)
    entry = {"result": result, "reviewer": reviewer, "reason": reason, "at": now()}
    if result == "found":
        fid = _next_id(doc)
        f = detectors._finding(pattern, f"manual-{fid}", sev, f"{pattern_name(pattern)} (manual check)", reason, [],
                               "manual", 1.0, where or "manual")
        f.update(id=fid, status="accepted", review={"decision": "accept", "reviewer": reviewer, "reason": reason,
                                                    "severity": sev, "decided_at": now()})
        doc["findings"].append(f)
        entry["finding"] = fid
    checks[pattern] = entry
    audit(run_dir, reviewer, "manual_check", pattern, before, entry)
    save(run_dir, doc)
    return entry


def recheck(run_dir: Path, fid: str, passed: bool, reason: str, reviewer: str) -> dict:
    """A person re-tests an observation that the tool cannot re-test by itself."""
    reason, reviewer = _required(reason, "a note of what was checked"), _required(reviewer, "a reviewer name")
    doc = load(run_dir)
    f = _get(doc, fid)
    if f["status"] != "accepted" or (f["client_decision"] or {}).get("decision") != "fixed":
        raise ValueError(f"{fid} is not a confirmed observation that the client marked as fixed")
    before = f["retest"]
    f["retest"] = {"run": "manual", "result": "passed" if passed else "still_present", "at": now(),
                   "note": f"{reviewer}: {reason}"}
    audit(run_dir, reviewer, "recheck", fid, before, f["retest"])
    save(run_dir, doc)
    return f


def _retest_result(f: dict, new: dict, new_keys: set[str]) -> tuple[str, str]:
    """'passed' needs proof that the same check really ran again. Anything less is 'inconclusive'."""
    if f["key"] in new_keys:
        return "still_present", ""
    if f["detector"] == "manual":
        return "inconclusive", "found by hand; re-check it by hand with `pp recheck`"
    if f["detector"] == "wording_llm" and "wording_llm" not in new["detector_versions"]:
        return "inconclusive", "found by the LLM wording check, which did not run in this re-test"
    # A pre-ticked add-on is reported as basket sneaking, but testing it needs only the checkbox check.
    need = "preticked_consent" if f["detector"] == "preticked" else f["pattern"]
    if need not in new["tested"].get(f["journey"], []):
        return "inconclusive", f"the re-test did not complete this check in journey '{f['journey']}'"
    return "passed", ""


def retest(run_dir: Path, retest_dir: Path) -> list[dict]:
    """Compare a run with a new capture of the same journeys.

    The new evidence is copied into this run. Anything the re-test finds that was not known before becomes a new candidate
    here, so a pattern that only changed its wording cannot slip through.
    """
    if run_dir.resolve() == retest_dir.resolve():
        raise ValueError("a run cannot be its own re-test")
    doc, new = load(run_dir), load(retest_dir)
    if any(r["run"] == retest_dir.name for r in doc.get("retests", [])):
        raise ValueError(f"{retest_dir.name} has already been used to re-test this run")
    prefix = f"retests/{retest_dir.name}"
    shutil.copytree(retest_dir / "evidence", run_dir / prefix / "evidence")
    new_keys = {f["key"] for f in new["findings"]}
    results = []
    for f in doc["findings"]:
        if f["status"] != "accepted" or (f["client_decision"] or {}).get("decision") != "fixed":
            continue
        before = f["retest"]
        result, note = _retest_result(f, new, new_keys)
        if result == "inconclusive" and before and before["run"] == "manual":
            continue  # keep the person's re-check: this run could not test the observation either way
        f["retest"] = {"run": retest_dir.name, "result": result, "note": note, "at": now()}
        audit(run_dir, "system", "retest", f["id"], before, f["retest"])
        results.append(f)
    known = {f["key"] for f in doc["findings"]}
    for nf in new["findings"]:
        if nf["key"] in known:
            continue
        ev = [{**e, "screenshot": f"{prefix}/{e['screenshot']}", "dom": f"{prefix}/{e['dom']}"} for e in nf["evidence"]]
        added = {**nf, "id": _next_id(doc), "evidence": ev, "status": "candidate", "review": None,
                 "client_decision": None, "retest": None, "found_in_retest": retest_dir.name}
        doc["findings"].append(added)
        audit(run_dir, "system", "found_in_retest", added["id"], None, {"run": retest_dir.name, "title": added["title"]})
    created = json.loads((retest_dir / "run.json").read_text(encoding="utf-8"))["created_at"]
    doc.setdefault("retests", []).append({"run": retest_dir.name, "created_at": created, "capture_errors": new["capture_errors"]})
    ledger.add_tree(run_dir, run_dir / prefix)
    save(run_dir, doc)
    return results


def untested_patterns(doc: dict) -> list[str]:
    """Guidelines patterns that neither a detector nor a person has checked in this run."""
    auto = {p for journey in doc.get("tested", {}).values() for p in journey}
    return [p for p in GUIDELINE_PATTERNS if p not in auto and p not in doc.get("manual_checks", {})]


def gate_blockers(doc: dict) -> list[str]:
    """Why a certificate cannot be generated yet (empty list: it can).

    Rule 4(15) asks for a certificate that the platform is free from dark patterns. So the capture must have worked, all
    13 patterns must have been checked, and no Critical or Major observation may remain, whatever the client's reason.
    """
    blockers = [f"capture problem, so part of the site was not checked: {e}" for e in doc.get("capture_errors", [])]
    blockers += [f"{pattern_name(p)} has not been checked (record a manual check with `pp manual`)" for p in untested_patterns(doc)]
    for f in doc["findings"]:
        if f["status"] == "candidate":
            blockers.append(f"{f['id']} has not been reviewed")
        if f["status"] != "accepted":
            continue
        name = f"{f['id']} ({severity(f)}, {f['pattern_name']})"
        decision = (f["client_decision"] or {}).get("decision")
        test = f["retest"] or {}
        if decision == "fixed" and test.get("result") == "passed":
            continue
        if decision == "accepted":
            if severity(f) in BLOCKING:
                blockers.append(f"{name} is still on the site: the client chose to keep it")
        elif decision == "fixed":
            why = {"still_present": "the re-test still found it",
                   "inconclusive": f"the re-test was inconclusive: {test.get('note')}"}.get(test.get("result"), "has not been re-tested")
            blockers.append(f"{name} is marked fixed but {why}")
        else:
            blockers.append(f"{name} has no client decision")
    return blockers


def check_ready(run_dir: Path) -> dict:
    """Load the findings, or raise if the gate or the evidence ledger does not pass."""
    doc = load(run_dir)
    ok, problems = ledger.verify(run_dir)
    blockers = gate_blockers(doc) + ([] if ok else [f"evidence ledger: {p}" for p in problems])
    if blockers:
        raise RuntimeError("blocked:\n  " + "\n  ".join(blockers))
    return doc


def counts(doc: dict) -> dict:
    acc = [f for f in doc["findings"] if f["status"] == "accepted"]
    return {
        "observations": len(acc),
        "by_severity": {s: sum(1 for f in acc if severity(f) == s) for s in ("Critical", "Major", "Minor")},
        "fixed_and_retested": sum(1 for f in acc if (f["retest"] or {}).get("result") == "passed"),
        "client_accepted": sum(1 for f in acc if (f["client_decision"] or {}).get("decision") == "accepted"),
        "rejected_by_reviewer": sum(1 for f in doc["findings"] if f["status"] == "rejected"),
    }
