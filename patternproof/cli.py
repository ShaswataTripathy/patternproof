"""pp: the PatternProof command line. Run `pp demo` for the full walkthrough on the local demo shop."""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from . import capture, documents, ledger, lint, record, server, workflow
from .patterns import GUIDELINE_PATTERNS, SEVERITIES, pattern_name

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"


def _new_run_dir(tag: str) -> Path:
    return RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{tag}"


def _shop(args) -> tuple[object | None, str | None]:
    if getattr(args, "shop_url", None):
        return None, args.shop_url.rstrip("/")
    httpd, base = server.start()
    return httpd, base


def _capture(journey_dir: Path, run_dir: Path, args) -> None:
    httpd, base = _shop(args)
    try:
        journeys = capture.load_journeys(journey_dir, base)
        print(f"Capturing {len(journeys)} journey(s) into {run_dir}")
        summary = capture.capture_run(journeys, run_dir, session_gap=args.session_gap, headless=not args.headed)
    finally:
        if httpd:
            httpd.shutdown()
    head = ledger.add_tree(run_dir)
    for j in summary["journeys"]:
        print(f"  {j['name']}: {j['sessions']} session(s){'  ERRORS: ' + '; '.join(j['errors']) if j['errors'] else ''}")
    print(f"Evidence ledger head {head[:16]}…")


def _print_findings(doc: dict) -> None:
    for f in doc["findings"]:
        print(f"  {f['id']}  {workflow.severity(f):8} {f['status']:9} {f['pattern_name']:22} {f['title']}")
    if not doc["findings"]:
        print("  no candidate findings" + (" in the part that could be checked" if doc.get("capture_errors") else ""))
    for e in doc.get("capture_errors", []):
        print("  CAPTURE PROBLEM:", e)
    if untested := workflow.untested_patterns(doc):
        print("  Not checked yet:", ", ".join(pattern_name(p) for p in untested))


def _retest(run_dir: Path, new_dir: Path) -> None:
    for f in workflow.retest(run_dir, new_dir):
        note = f["retest"].get("note")
        print(f"  {f['id']} {f['pattern_name']}: {f['retest']['result']}{f' ({note})' if note else ''}")
    for f in workflow.load(run_dir)["findings"]:
        if f.get("found_in_retest") == new_dir.name:
            print(f"  {f['id']} NEW, needs review: {f['title']}")


def cmd_serve(args):
    httpd, base = server.start(args.port)
    print(f"Demo shop running: {base}/dark/  and  {base}/clean/   (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        httpd.shutdown()


def cmd_capture(args):
    run_dir = Path(args.out) if args.out else _new_run_dir(Path(args.journeys).name)
    _capture(Path(args.journeys), run_dir, args)
    print(run_dir)


def cmd_detect(args):
    doc, warnings = workflow.detect(Path(args.run), use_llm=args.llm)
    for w in warnings:
        print("WARNING:", w)
    _print_findings(doc)


def cmd_list(args):
    _print_findings(workflow.load(Path(args.run)))


def cmd_review(args):
    f = workflow.review(Path(args.run), args.id, args.decision == "accept", args.reason, args.reviewer, args.severity)
    print(f"{f['id']}: {f['status']} ({workflow.severity(f)})")


def cmd_decide(args):
    f = workflow.client_decide(Path(args.run), args.id, args.decision, args.reason or "", args.by)
    print(f"{f['id']}: client decision {args.decision}")


def cmd_retest(args):
    run_dir = Path(args.run)
    new_dir = _new_run_dir("retest")
    _capture(Path(args.journeys), new_dir, args)
    workflow.detect(new_dir, use_llm=args.llm)
    _retest(run_dir, new_dir)


def cmd_manual(args):
    entry = workflow.manual_check(Path(args.run), args.pattern, args.result, args.note, args.reviewer, args.severity, args.where)
    print(f"{pattern_name(args.pattern)}: {args.result}" + (f" ({entry['finding']})" if "finding" in entry else ""))


def cmd_recheck(args):
    f = workflow.recheck(Path(args.run), args.id, args.result == "passed", args.note, args.reviewer)
    print(f"{f['id']}: {f['retest']['result']}")


def cmd_report(args):
    for p in documents.report(Path(args.run), args.entity, draft=args.draft, pdf=not args.no_pdf):
        print(p)


def cmd_certificate(args):
    print(documents.certificate(Path(args.run), args.entity, args.signatory_name or "", args.signatory_role or ""))


def cmd_record(args):
    out = record.publish(Path(args.run), args.entity, certificate_signed=args.certificate_signed, status=args.status)
    print(out / "index.html")


def cmd_verify(args):
    ok, problems = ledger.verify(Path(args.run))
    print("Evidence ledger: OK" if ok else "Evidence ledger: FAILED\n  " + "\n  ".join(problems))
    sys.exit(0 if ok else 1)


def cmd_verify_record(args):
    ok, msg = record.verify(Path(args.record), args.public_key)
    print(("OK: " if ok else "FAILED: ") + msg)
    sys.exit(0 if ok else 1)


def cmd_lint(args):
    paths = [Path(p) for p in args.paths] or [ROOT / "patternproof" / "templates", RUNS]
    hits = lint.scan([p for p in paths if p.exists()])
    for f, no, word in hits:
        print(f"{f}:{no}: banned word '{word}'")
    print("Banned-word check: " + ("passed" if not hits else f"{len(hits)} hit(s)"))
    sys.exit(1 if hits else 0)


def cmd_quickscan(args):
    from . import quickscan
    journeys, skipped = quickscan.journeys_for(args.urls)
    for s in skipped:
        print("SKIPPED", s)
    if not journeys:
        sys.exit("nothing to scan")
    run_dir = _new_run_dir("quickscan")
    capture.capture_run(journeys, run_dir, session_gap=args.session_gap, headless=True)
    ledger.add_tree(run_dir)
    doc, warnings = workflow.detect(run_dir, use_llm=args.llm)
    for w in warnings:
        print("WARNING:", w)
    _print_findings(doc)
    print(run_dir)


def cmd_demo(args):
    """End to end on the demo shop: dark run -> review -> client fixes -> re-test on the clean shop -> certificate -> record."""
    entity = "PatternShop Demo Pvt Ltd"
    run_dir = _new_run_dir("demo")
    print("1. Capture the dark-pattern variant")
    _capture(ROOT / "journeys" / "dark", run_dir, args)
    print("2. Detect candidate findings")
    doc, warnings = workflow.detect(run_dir, use_llm=args.llm)
    for w in warnings:
        print("WARNING:", w)
    _print_findings(doc)
    print("3. Draft report (candidates, not for the client)")
    documents.report(run_dir, entity, draft=True, pdf=not args.no_pdf)
    print("4. Reviewer decisions (demo reviewer accepts every candidate)")
    for f in doc["findings"]:
        workflow.review(run_dir, f["id"], True, "Demo: evidence checked against the step screenshots.", "demo-reviewer")
    print("5. Client report")
    documents.report(run_dir, entity, draft=False, pdf=not args.no_pdf)
    print("6. Client marks every observation fixed (the demo 'fix' is the clean variant of the shop)")
    for f in workflow.load(run_dir)["findings"]:
        workflow.client_decide(run_dir, f["id"], "fixed", "Changed in release 2.4 (demo).", "client-owner")
    print("7. Re-test against the clean variant")
    new_dir = _new_run_dir("demo-retest")
    _capture(ROOT / "journeys" / "clean", new_dir, args)
    workflow.detect(new_dir)
    _retest(run_dir, new_dir)
    print("   Manual checks of the patterns the tool cannot test (simulated)")
    for pattern in workflow.untested_patterns(workflow.load(run_dir)):
        workflow.manual_check(run_dir, pattern, "none", "Demo: simulated manual check.", "demo-reviewer")
    print("8. Certificate for the client to sign")
    try:
        print("  ", documents.certificate(run_dir, entity))
    except RuntimeError as e:
        print("  ", e)
        return
    print("9. Factual self-audit record (in real use: only after the client e-signs)")
    out = record.publish(run_dir, entity, certificate_signed="Simulated in demo; real flow waits for the client's e-signature")
    print("  ", out / "index.html")
    ok, msg = record.verify(out / "record.json")
    print("10. Checks")
    print(f"   record signature: {msg}")
    ok_l, problems = ledger.verify(run_dir)
    print(f"   evidence ledger: {'OK' if ok_l else problems}")
    hits = lint.scan([ROOT / "patternproof" / "templates", run_dir])
    print(f"   banned words: {'none' if not hits else hits}")
    print(f"\nOpen {run_dir / 'report.html'} and {out / 'index.html'}")


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="pp", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def capture_opts(p):
        p.add_argument("--shop-url", help="use an already running demo shop instead of starting one")
        p.add_argument("--session-gap", type=float, default=5.0, help="seconds between sessions of the same journey")
        p.add_argument("--headed", action="store_true", help="show the browser")

    p = sub.add_parser("serve", help="run the demo shop"); p.add_argument("--port", type=int, default=8765); p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("capture", help="run journeys and capture evidence"); p.add_argument("journeys"); p.add_argument("--out"); capture_opts(p); p.set_defaults(fn=cmd_capture)
    p = sub.add_parser("detect", help="find candidate dark patterns in a run"); p.add_argument("run"); p.add_argument("--llm", action="store_true", help="also run the Claude wording detector"); p.set_defaults(fn=cmd_detect)
    p = sub.add_parser("list", help="list findings"); p.add_argument("run"); p.set_defaults(fn=cmd_list)
    p = sub.add_parser("review", help="reviewer accepts or rejects a finding")
    p.add_argument("run"); p.add_argument("id"); p.add_argument("decision", choices=["accept", "reject"])
    p.add_argument("--reason", required=True); p.add_argument("--reviewer", required=True)
    p.add_argument("--severity", choices=["Critical", "Major", "Minor"]); p.set_defaults(fn=cmd_review)
    p = sub.add_parser("decide", help="client marks an observation fixed or accepted")
    p.add_argument("run"); p.add_argument("id"); p.add_argument("decision", choices=["fixed", "accepted"])
    p.add_argument("--reason"); p.add_argument("--by", required=True); p.set_defaults(fn=cmd_decide)
    p = sub.add_parser("retest", help="re-run journeys and check fixed observations"); p.add_argument("run"); p.add_argument("journeys")
    p.add_argument("--llm", action="store_true"); capture_opts(p); p.set_defaults(fn=cmd_retest)
    p = sub.add_parser("manual", help="record a person's check of one of the 13 patterns"); p.add_argument("run")
    p.add_argument("pattern", choices=GUIDELINE_PATTERNS); p.add_argument("result", choices=["none", "found"])
    p.add_argument("--note", required=True, help="what was checked, or what was found"); p.add_argument("--reviewer", required=True)
    p.add_argument("--severity", choices=SEVERITIES, default="Major"); p.add_argument("--where", default="", help="journey or page"); p.set_defaults(fn=cmd_manual)
    p = sub.add_parser("recheck", help="a person re-tests a fixed observation the tool cannot re-test"); p.add_argument("run"); p.add_argument("id")
    p.add_argument("result", choices=["passed", "still_present"]); p.add_argument("--note", required=True)
    p.add_argument("--reviewer", required=True); p.set_defaults(fn=cmd_recheck)
    p = sub.add_parser("report", help="observations report (HTML + PDF)"); p.add_argument("run"); p.add_argument("--entity", required=True)
    p.add_argument("--draft", action="store_true", help="include unreviewed candidates"); p.add_argument("--no-pdf", action="store_true"); p.set_defaults(fn=cmd_report)
    p = sub.add_parser("certificate", help="self-audit certificate for the client to sign (gated)"); p.add_argument("run"); p.add_argument("--entity", required=True)
    p.add_argument("--signatory-name"); p.add_argument("--signatory-role"); p.set_defaults(fn=cmd_certificate)
    p = sub.add_parser("record", help="publish the signed factual record + badge"); p.add_argument("run"); p.add_argument("--entity", required=True)
    p.add_argument("--certificate-signed", required=True, help="e.g. 'Signed 2027-01-05 by A. Shah, Director (Aadhaar eSign ref …)'")
    p.add_argument("--status", default="Current", choices=record.STATUSES); p.set_defaults(fn=cmd_record)
    p = sub.add_parser("verify", help="check the evidence ledger of a run"); p.add_argument("run"); p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("verify-record", help="check a record's signature"); p.add_argument("record"); p.add_argument("--public-key"); p.set_defaults(fn=cmd_verify_record)
    p = sub.add_parser("lint", help="banned-word check"); p.add_argument("paths", nargs="*"); p.set_defaults(fn=cmd_lint)
    p = sub.add_parser("quickscan", help="free quick scan of public pages (honours robots.txt)"); p.add_argument("urls", nargs="+")
    p.add_argument("--session-gap", type=float, default=10.0); p.add_argument("--llm", action="store_true"); p.set_defaults(fn=cmd_quickscan)
    p = sub.add_parser("demo", help="full walkthrough on the demo shop"); capture_opts(p)
    p.add_argument("--llm", action="store_true"); p.add_argument("--no-pdf", action="store_true"); p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except FileNotFoundError as e:
        sys.exit(f"error: not found: {e.filename}")
    except (ValueError, RuntimeError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
