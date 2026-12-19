"""Observations report and the client's self-audit certificate (HTML, plus PDF via Chromium)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import capture, ledger, workflow
from .patterns import pattern_name

IST = timezone(timedelta(hours=5, minutes=30))  # dates on documents are Indian dates

TEMPLATES = Path(__file__).resolve().parent / "templates"
env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))

FIX = {
    "drip_pricing": "Show every mandatory charge (delivery, convenience, platform fees) with the first price the buyer sees, "
                    "or at the latest in the first basket total.",
    "basket_sneaking": "Add nothing to the basket, and pre-select no paid add-on or donation, without an explicit action by the buyer.",
    "preticked_consent": "Leave consent boxes unticked by default; ask for each purpose separately.",
    "false_urgency": "Use timers only for real, fixed deadlines that are the same for every visitor; base stock claims on live inventory.",
    "subscription_trap": "Let users cancel online in about as many steps as it took to subscribe, without a phone call.",
    "confirm_shaming": "Use neutral decline wording such as 'No thanks'.",
    "trick_question": "Word each choice positively and plainly, so ticking the box clearly means yes to one thing.",
}


def _journeys(run_dir: Path) -> list[dict]:
    return [d["journey"] for d in capture.load_run(run_dir).values()]


def _checked_dates(run_dir: Path) -> list[str]:
    """The days evidence was captured, including re-tests."""
    stamps = [json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["created_at"]]
    stamps += [r["created_at"] for r in workflow.load(run_dir).get("retests", [])]
    return sorted({datetime.fromisoformat(s).astimezone(IST).date().isoformat() for s in stamps})


def _reviewers(doc: dict) -> list[str]:
    names = {f["review"]["reviewer"] for f in doc["findings"] if f["review"]}
    return sorted(names | {c["reviewer"] for c in doc.get("manual_checks", {}).values()})


def _pdf(html_path: Path) -> Path | None:
    from playwright.sync_api import sync_playwright
    pdf = html_path.with_suffix(".pdf")
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            page.goto(html_path.resolve().as_uri(), wait_until="load")
            page.pdf(path=str(pdf), format="A4", print_background=True,
                     margin={"top": "14mm", "bottom": "14mm", "left": "10mm", "right": "10mm"})
            b.close()
    except Exception as exc:  # the HTML is still usable
        print(f"WARNING: could not make {pdf.name}: {exc}", file=sys.stderr)
        return None
    return pdf


def report(run_dir: Path, entity: str, draft: bool, pdf: bool = True) -> list[Path]:
    doc = workflow.load(run_dir)
    show = [f for f in doc["findings"] if f["status"] == "accepted" or (draft and f["status"] == "candidate")]
    order = {"Critical": 0, "Major": 1, "Minor": 2}
    rows = []
    for f in sorted(show, key=lambda f: (order[workflow.severity(f)], f["id"])):
        status = {"candidate": "candidate, not reviewed", "accepted": "confirmed by reviewer"}[f["status"]]
        rows.append({**f, "severity": workflow.severity(f), "status_text": status,
                     "fix": FIX.get(f["pattern"], "See the Guidelines description for this pattern.")})
    summary = {s: sum(1 for r in rows if r["severity"] == s) for s in ("Critical", "Major", "Minor")}
    html = env.get_template("report.html.j2").render(
        entity=entity, run=doc["run"], generated_at=datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
        methodology_version=doc["methodology_version"], draft=draft, journeys=_journeys(run_dir),
        capture_errors=doc.get("capture_errors", []), summary=summary, findings=rows,
        untested=[pattern_name(p) for p in workflow.untested_patterns(doc)],
        manual_checks=[{**c, "name": pattern_name(p)} for p, c in doc.get("manual_checks", {}).items()], ledger_head=ledger.head(run_dir))
    out = run_dir / ("report-draft.html" if draft else "report.html")
    out.write_text(html, encoding="utf-8")
    files = [out]
    if pdf and (p := _pdf(out)):
        files.append(p)
    workflow.audit(run_dir, "system", "report", out.name, None, {"draft": draft, "observations": len(rows)})
    ledger.append(run_dir, files + [run_dir / workflow.AUDIT_LOG])
    return files


def certificate(run_dir: Path, entity: str, signatory_name: str = "", signatory_role: str = "") -> Path:
    doc = workflow.check_ready(run_dir)
    html = env.get_template("certificate.html.j2").render(
        entity=entity, reviewers=", ".join(_reviewers(doc)),
        journeys=_journeys(run_dir), checked_dates=", ".join(_checked_dates(run_dir)),
        counts=workflow.counts(doc), methodology_version=doc["methodology_version"], ledger_head=ledger.head(run_dir),
        signatory_name=signatory_name, signatory_role=signatory_role)
    out = run_dir / "certificate-for-client-signature.html"
    out.write_text(html, encoding="utf-8")
    workflow.audit(run_dir, "system", "certificate_generated", out.name, None, {"entity": entity})
    files = [out] + ([p] if (p := _pdf(out)) else [])
    ledger.append(run_dir, files + [run_dir / workflow.AUDIT_LOG])
    return out
