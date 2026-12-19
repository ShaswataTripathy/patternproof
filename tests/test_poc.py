"""Detector fixtures: every detector must flag the dark shop and pass the clean shop."""

import json
import shutil
from pathlib import Path

import pytest

from patternproof import capture, extract, ledger, lint, record, server, workflow

ROOT = Path(__file__).resolve().parent.parent
RULE_PATTERNS = {"drip_pricing", "basket_sneaking", "preticked_consent", "false_urgency", "subscription_trap",
                 "confirm_shaming", "trick_question"}


@pytest.fixture(scope="session")
def runs(tmp_path_factory):
    httpd, base = server.start()
    out = {}
    try:
        for variant in ("dark", "clean"):
            run_dir = tmp_path_factory.mktemp(variant)
            capture.capture_run(capture.load_journeys(ROOT / "journeys" / variant, base), run_dir, session_gap=3)
            ledger.add_tree(run_dir)
            workflow.detect(run_dir)
            out[variant] = run_dir
    finally:
        httpd.shutdown()
    return out


def test_dark_shop_flags_every_rule_pattern(runs):
    found = {f["pattern"] for f in workflow.load(runs["dark"])["findings"]}
    assert RULE_PATTERNS <= found, f"missing: {RULE_PATTERNS - found}"


def test_clean_shop_has_no_findings(runs):
    findings = workflow.load(runs["clean"])["findings"]
    assert findings == [], [f["title"] for f in findings]


def test_every_finding_links_existing_evidence(runs):
    for f in workflow.load(runs["dark"])["findings"]:
        assert f["evidence"], f["id"]
        for e in f["evidence"]:
            assert (runs["dark"] / e["screenshot"]).exists()


def test_har_has_no_cookies(runs):
    for har in runs["dark"].rglob("network.har"):
        for entry in json.loads(har.read_text(encoding="utf-8"))["log"]["entries"]:
            names = {h["name"].lower() for h in entry["request"]["headers"] + entry["response"]["headers"]}
            assert not names & capture.SENSITIVE_HEADERS


def test_gate_blocks_until_fixed_and_retested(runs, tmp_path):
    run_dir = tmp_path / "gate"
    shutil.copytree(runs["dark"], run_dir)
    doc = workflow.load(run_dir)
    assert workflow.gate_blockers(doc)  # unreviewed candidates block
    for f in doc["findings"]:
        workflow.review(run_dir, f["id"], True, "checked", "tester")
    minor = next(f["id"] for f in doc["findings"] if f["suggested_severity"] == "Minor")
    for f in doc["findings"]:
        if f["id"] == minor:
            workflow.client_decide(run_dir, minor, "accepted", "Stock figure comes from live inventory", "client")
        else:
            workflow.client_decide(run_dir, f["id"], "fixed", "", "client")
    assert workflow.gate_blockers(workflow.load(run_dir))  # fixed but not re-tested still blocks
    workflow.retest(run_dir, runs["clean"])
    assert workflow.gate_blockers(workflow.load(run_dir))  # patterns nobody checked still block
    for p in workflow.untested_patterns(workflow.load(run_dir)):
        workflow.manual_check(run_dir, p, "none", "walked through by hand", "tester")
    assert workflow.gate_blockers(workflow.load(run_dir)) == []
    assert workflow.counts(workflow.load(run_dir))["client_accepted"] == 1


def test_client_accept_needs_reason(runs, tmp_path):
    run_dir = tmp_path / "reason"
    shutil.copytree(runs["dark"], run_dir)
    fid = workflow.load(run_dir)["findings"][0]["id"]
    workflow.review(run_dir, fid, True, "checked", "tester")
    with pytest.raises(ValueError):
        workflow.client_decide(run_dir, fid, "accepted", "  ", "client")


def test_ledger_detects_tampering(runs, tmp_path):
    run_dir = tmp_path / "tamper"
    shutil.copytree(runs["dark"], run_dir)
    assert ledger.verify(run_dir)[0]
    shot = next(run_dir.rglob("step-01.png"))
    shot.write_bytes(shot.read_bytes() + b"x")
    ok, problems = ledger.verify(run_dir)
    assert not ok and any("step-01.png" in p for p in problems)


def test_record_signature_and_tamper(tmp_path, monkeypatch):
    monkeypatch.setattr(record, "KEY_DIR", tmp_path / "keys")
    priv, key_id, pub = record.load_or_create_key(tmp_path / "keys")
    facts = {"entity": "X", "counts": {"observations": 2}}
    rec = {"alg": "Ed25519", "key_id": key_id, "public_key": pub,
           "signature": record._b64(priv.sign(record.canonical(facts))), "facts": facts}
    p = tmp_path / "record.json"
    p.write_text(json.dumps(rec), encoding="utf-8")
    assert record.verify(p, pub)[0]
    rec["facts"]["counts"]["observations"] = 0
    p.write_text(json.dumps(rec), encoding="utf-8")
    assert not record.verify(p, pub)[0]


def test_templates_pass_banned_word_check():
    assert lint.scan([ROOT / "patternproof" / "templates"]) == []
    assert lint.scan_text("This site is certified dark-pattern free") == ["certified", "dark-pattern free"]


def test_price_parsing():
    rows = extract.parse_prices("Subtotal\t₹598\nConvenience fee ₹29\nOrder total ₹1,234.50\nAdd ₹10 donation to X")
    assert [(r["label"], r["amount"], r["kind"]) for r in rows] == [
        ("Subtotal", 598.0, "subtotal"), ("Convenience fee", 29.0, "fee"), ("Order total", 1234.5, "total")]


def test_urgency_parsing():
    u = extract.parse_urgency("Hurry! Sale ends in 09:59\nOnly 2 left in stock!\nOpen 10:00 to 18:00")
    assert u["timers"] == [{"text": "Hurry! Sale ends in 09:59", "seconds": 599}]
    assert u["stock_claims"] == ["Only 2 left in stock!"]
