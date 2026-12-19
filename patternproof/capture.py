"""Journey runner: replays a scripted journey in a fresh browser and captures evidence at every step."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus, urljoin

from playwright.sync_api import Browser, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from . import extract

USER_AGENT = "Mozilla/5.0 (compatible; PatternProofBot/0.1; self-audit evidence capture)"
DEFAULT_CART_SELECTOR = "[data-cart-item], .cart-item, [class*='cart-item'], [class*='CartItem']"
INTERACTIONS = {"click", "check", "uncheck", "fill", "select"}
SENSITIVE_HEADERS = {"cookie", "set-cookie", "authorization", "proxy-authorization", "x-api-key"}

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # names become folder names
BLOCK_PAGE_RE = re.compile(r"^(?:just a moment|attention required|access denied|are you a robot|robot check|pardon our interruption)", re.I)
SECRET_PREFIX = "env:"
REDACTED = "[redacted]"

# A stable id for a control. A name alone is shared by every box in a group, so it is combined with the value.
CONTROL_ID_JS = "(el) => el.id || (el.name ? (el.type === 'checkbox' || el.type === 'radio' ? `${el.name}=${el.value}` : el.name) : null)"

SNAPSHOT_JS = """
(cartSel) => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const labelFor = (el) => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return l.innerText.trim(); }
    const p = el.closest('label'); return p ? p.innerText.trim() : (el.getAttribute('aria-label') || '');
  };
  // Styled checkboxes usually hide the real input and show the label instead.
  const shown = (el) => vis(el) || [...(el.labels || [])].some(vis);
  const controlId = __CONTROL_ID__;
  return {
    title: document.title,
    text: document.body ? document.body.innerText : '',
    clickables: [...document.querySelectorAll("button, a, [role=button], input[type=submit], input[type=button]")]
      .filter(vis)
      .map((el) => ({ tag: el.tagName.toLowerCase(), id: el.id || null,
                      text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 200) }))
      .filter((c) => c.text),
    checkboxes: [...document.querySelectorAll("input[type=checkbox], input[type=radio]")]
      .map((el) => ({ id: controlId(el), type: el.type, checked: el.checked,
                      default_checked: el.defaultChecked, label: labelFor(el).slice(0, 300), visible: shown(el) })),
    cart_items: [...document.querySelectorAll(cartSel)]
      .filter((el) => vis(el) && !(el.parentElement && el.parentElement.closest(cartSel))).map((el) => el.innerText.trim()),
  };
}
""".replace("__CONTROL_ID__", CONTROL_ID_JS)


@dataclass
class Journey:
    name: str
    site: str
    steps: list[dict]
    sessions: int = 1
    description: str = ""
    expected_items: list[str] = field(default_factory=list)
    cart_selector: str = DEFAULT_CART_SELECTOR
    source: str = ""

    @classmethod
    def load(cls, path: Path, shop_base: str | None = None) -> "Journey":
        data = json.loads(path.read_text(encoding="utf-8"))
        if missing := [k for k in ("name", "site", "steps") if not data.get(k)]:
            raise ValueError(f"{path.name}: missing {', '.join(missing)}")
        site = data["site"]
        if "{shop}" in site:
            if not shop_base:
                raise ValueError(f"{path.name} targets the fixture shop; start it or pass --shop-url")
            site = site.replace("{shop}", shop_base)
        return cls(name=data["name"], site=site, steps=data["steps"], sessions=int(data.get("sessions", 1)),
                   description=data.get("description", ""), expected_items=data.get("expected_items", []),
                   cart_selector=data.get("cart_selector", DEFAULT_CART_SELECTOR), source=str(path))

    def to_dict(self) -> dict:
        return {"name": self.name, "site": self.site, "sessions": self.sessions, "description": self.description,
                "expected_items": self.expected_items, "cart_selector": self.cart_selector, "steps": self.steps, "source": Path(self.source).name}


def load_journeys(journey_dir: Path, shop_base: str | None) -> list[Journey]:
    journeys = [Journey.load(p, shop_base) for p in sorted(journey_dir.glob("*.json"))]
    if not journeys:
        raise ValueError(f"no journey files (*.json) in {journey_dir}")
    return journeys


def _check(journeys: list[Journey]) -> None:
    """Fail before opening a browser, not halfway through a capture."""
    names = set()
    for j in journeys:
        if not NAME_RE.fullmatch(j.name):
            raise ValueError(f"journey name {j.name!r}: use letters, digits, dots, dashes and underscores only")
        if j.name.lower() in names:
            raise ValueError(f"two journeys are named {j.name!r}; names must be unique")
        names.add(j.name.lower())
        if j.sessions < 1:
            raise ValueError(f"{j.name}: sessions must be at least 1")
        for i, step in enumerate(j.steps, 1):
            action = step.get("action")
            if action not in INTERACTIONS | {"goto", "wait"}:
                raise ValueError(f"{j.name} step {i}: unknown action {action!r}")
            if need := {"goto": "url", "wait": None}.get(action, "selector"):
                if not step.get(need):
                    raise ValueError(f"{j.name} step {i}: {action} needs {need!r}")
        _secrets(j)


def _value(step: dict) -> str:
    """A step value. 'env:NAME' reads an environment variable, so passwords never sit in journey files or evidence."""
    value = str(step.get("value", ""))
    if not value.startswith(SECRET_PREFIX):
        return value
    name = value[len(SECRET_PREFIX):]
    if not os.environ.get(name):
        raise ValueError(f"environment variable {name} is not set (used by step {step.get('label', step['action'])!r})")
    return os.environ[name]


def _secrets(journey: Journey) -> list[str]:
    found = {_value(s) for s in journey.steps if str(s.get("value", "")).startswith(SECRET_PREFIX)}
    forms = {f for v in found for f in (v, quote(v), quote(v, safe=""), quote_plus(v), json.dumps(v)[1:-1])}
    return sorted(forms, key=len, reverse=True)


def _redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        text = text.replace(s, REDACTED)
    return text


def _redact_all(obj, secrets: list[str]):
    if isinstance(obj, str):
        return _redact(obj, secrets)
    if isinstance(obj, list):
        return [_redact_all(x, secrets) for x in obj]
    if isinstance(obj, dict):
        return {k: _redact_all(v, secrets) for k, v in obj.items()}
    return obj


def _sanitize_har(path: Path, secrets: list[str]) -> None:
    """Drop cookies, auth headers and submitted form data from the HAR. Bodies are never recorded."""
    if not path.exists():
        return
    har = json.loads(path.read_text(encoding="utf-8"))
    for entry in har.get("log", {}).get("entries", []):
        for part in (entry.get("request", {}), entry.get("response", {})):
            part["headers"] = [h for h in part.get("headers", []) if h.get("name", "").lower() not in SENSITIVE_HEADERS]
            part["cookies"] = []
            part.pop("postData", None)
    path.write_text(json.dumps(_redact_all(har, secrets), indent=1), encoding="utf-8")


def _settle(page) -> None:
    page.wait_for_timeout(300)
    page.wait_for_load_state("load")
    page.wait_for_timeout(200)


def _snapshot(page, cart_selector: str) -> dict:
    """Read the page. If it navigates while being read, wait and try once more."""
    try:
        return page.evaluate(SNAPSHOT_JS, cart_selector)
    except PlaywrightError:
        page.wait_for_timeout(1000)
        page.wait_for_load_state("load")
        return page.evaluate(SNAPSHOT_JS, cart_selector)


def _mark_ticking(page, urgency: dict) -> None:
    """Read the timers again a moment later, to tell running countdowns from fixed clock times."""
    if not urgency["timers"]:
        return
    page.wait_for_timeout(1500)
    again = extract.parse_urgency(page.evaluate("() => document.body ? document.body.innerText : ''"))["timers"]
    for t in urgency["timers"]:
        t["ticking"] = any(extract.timer_key(u) == extract.timer_key(t) and 0 < t["seconds"] - u["seconds"] <= 30 for u in again)


def _perform(page, journey: Journey, step: dict, touched: list[str]) -> None:
    action = step["action"]
    if action == "goto":
        resp = page.goto(urljoin(journey.site, step["url"]), wait_until="load")
        if resp and resp.status >= 400:
            raise RuntimeError(f"the site answered HTTP {resp.status}")
    elif action == "wait":
        page.wait_for_timeout(int(step.get("ms", 1000)))
    else:
        loc = page.locator(step["selector"]).first
        loc.wait_for(state="visible", timeout=10_000)
        # Clicking a label operates its checkbox, so record the checkbox as touched.
        target = loc.evaluate(f"(el) => {{ const l = el.closest('label'); return ({CONTROL_ID_JS})((l && l.control) || el); }}")
        if target:
            touched.append(target)
        if action in ("click", "check", "uncheck"):
            getattr(loc, action)()
        elif action == "fill":
            loc.fill(_value(step))
        else:
            loc.select_option(_value(step))
    _settle(page)
    if BLOCK_PAGE_RE.search(page.title().strip()):
        raise RuntimeError(f"the site showed a block page: {page.title()!r}")


def _record_step(page, journey: Journey, out: Path, i: int, step: dict, touched: list[str], secrets: list[str]) -> dict:
    stem = f"step-{i:02d}"
    captured_at = time.time()  # taken with the text, before the slower screenshot, because timers are compared against it
    snap = _snapshot(page, journey.cart_selector)
    urgency = extract.parse_urgency(snap["text"])
    _mark_ticking(page, urgency)
    secret_fields = [page.locator(s["selector"]) for s in journey.steps if str(s.get("value", "")).startswith(SECRET_PREFIX)]
    page.screenshot(path=str(out / f"{stem}.png"), full_page=True, mask=[page.locator("input[type=password]"), *secret_fields])
    (out / f"{stem}.html").write_text(_redact(page.content(), secrets), encoding="utf-8")
    return _redact_all({
        "no": i, "label": step.get("label", step["action"]), "action": step["action"], "phase": step.get("phase"),
        "url": page.url, "title": snap["title"], "captured_at": captured_at,
        "screenshot": f"{stem}.png", "dom": f"{stem}.html",
        "touched_ids": list(touched), "text": snap["text"],
        "prices": extract.parse_prices(snap["text"]), "urgency": urgency,
        "clickables": snap["clickables"], "checkboxes": snap["checkboxes"], "cart_items": snap["cart_items"],
    }, secrets)


def _run_session(browser: Browser, journey: Journey, out: Path, session_no: int) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    secrets = _secrets(journey)
    started_at = datetime.now(timezone.utc).isoformat()
    har = out / "network.har"
    touched: list[str] = []
    steps: list[dict] = []
    error = None
    try:
        ctx = browser.new_context(record_har_path=str(har), record_har_content="omit", user_agent=USER_AGENT,
                                  viewport={"width": 1280, "height": 900}, locale="en-IN", timezone_id="Asia/Kolkata")
        try:
            page = ctx.new_page()
            for i, step in enumerate(journey.steps, 1):
                label = f"step {i} ({step.get('label', step['action'])})"
                try:
                    _perform(page, journey, step, touched)
                except Exception as exc:  # record and stop: a broken journey is itself a result for the reviewer
                    error = f"{label}: {exc}"
                try:
                    steps.append(_record_step(page, journey, out, i, step, touched, secrets))
                except Exception as exc:
                    error = error or f"{label}: could not record the page: {exc}"
                if error:
                    break
        finally:
            ctx.close()  # flushes the HAR
    finally:
        _sanitize_har(har, secrets)
    capture = {"journey": journey.name, "session": session_no, "error": _redact(error, secrets) if error else None,
               "started_at": started_at, "steps": steps}
    (out / "capture.json").write_text(json.dumps(capture, indent=1, ensure_ascii=False), encoding="utf-8")
    return capture


def capture_run(journeys: list[Journey], run_dir: Path, session_gap: float = 5.0, headless: bool = True) -> dict:
    """Run every journey (each session in a fresh browser context) and write evidence under run_dir/evidence."""
    _check(journeys)
    if (run_dir / "run.json").exists():
        raise ValueError(f"{run_dir} already holds a run; choose a new folder")
    run_dir.mkdir(parents=True, exist_ok=True)
    summary = {"created_at": datetime.now(timezone.utc).isoformat(), "journeys": []}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        for j in journeys:
            jdir = run_dir / "evidence" / j.name
            jdir.mkdir(parents=True, exist_ok=True)
            (jdir / "journey.json").write_text(json.dumps(j.to_dict(), indent=1), encoding="utf-8")
            errors = []
            for s in range(1, j.sessions + 1):
                if s > 1:
                    time.sleep(session_gap)
                cap = _run_session(browser, j, jdir / f"session-{s}", s)
                if cap["error"]:
                    errors.append(cap["error"])
            summary["journeys"].append({"name": j.name, "site": j.site, "sessions": j.sessions, "errors": errors})
        browser.close()
    (run_dir / "run.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def load_run(run_dir: Path) -> dict:
    """Read captures back: {journey_name: {"journey": {...}, "sessions": [capture, ...]}}."""
    out = {}
    for jdir in sorted((run_dir / "evidence").iterdir()):
        if not jdir.is_dir():
            continue
        sessions = [json.loads(p.read_text(encoding="utf-8"))
                    for p in sorted(jdir.glob("session-*/capture.json"), key=lambda p: int(p.parent.name.split("-")[1]))]
        out[jdir.name] = {"journey": json.loads((jdir / "journey.json").read_text(encoding="utf-8")), "sessions": sessions}
    return out
