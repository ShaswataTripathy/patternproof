"""Regression tests: each one covers a bug that was fixed, so it cannot come back unnoticed."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from patternproof import capture, cli, detectors, documents, extract, ledger, quickscan, record, workflow
from patternproof.patterns import GUIDELINE_PATTERNS

ALL_AUTO = ["basket_sneaking", "confirm_shaming", "drip_pricing", "false_urgency", "preticked_consent",
            "subscription_trap", "trick_question"]


# --- helpers: small runs without a browser ---------------------------------------------------------------------------

def finding(fid="F-001", pattern="confirm_shaming", sev="Major", key="no thanks", detector="wording_rules"):
    f = detectors._finding(pattern, key, sev, f"title {key}", "detail", [], detector, 0.9, "checkout")
    return {**f, "id": fid}


def make_run(path, findings=(), errors=(), tested=ALL_AUTO, versions=None):
    ev = path / "evidence" / "checkout"
    ev.mkdir(parents=True)
    (ev / "journey.json").write_text(json.dumps({"name": "checkout", "site": "https://shop.example/", "steps": []}), encoding="utf-8")
    (path / "run.json").write_text(json.dumps({"created_at": "2026-12-19T20:00:00+00:00", "journeys": []}), encoding="utf-8")
    ledger.add_tree(path)
    doc = {"run": path.name, "methodology_version": "t", "detector_versions": versions or {}, "capture_errors": list(errors),
           "tested": {"checkout": list(tested)}, "manual_checks": {}, "retests": [], "findings": list(findings)}
    workflow.audit(path, "system", "detect", path.name)
    workflow.save(path, doc)
    return path


def fixed_run(tmp_path, **kw):
    run = make_run(tmp_path / "run", [finding(**kw)])
    workflow.review(run, "F-001", True, "checked", "asha")
    workflow.client_decide(run, "F-001", "fixed", "", "client")
    return run


def check_rest_by_hand(run):
    for p in workflow.untested_patterns(workflow.load(run)):
        workflow.manual_check(run, p, "none", "walked through", "asha")


def step(no=1, text="", **kw):
    s = {"no": no, "label": f"s{no}", "action": "click", "phase": None, "url": "u", "title": "", "captured_at": 0.0,
         "screenshot": "a.png", "dom": "a.html", "touched_ids": [], "text": text, "prices": extract.parse_prices(text),
         "urgency": extract.parse_urgency(text), "clickables": [], "checkboxes": [], "cart_items": []}
    return {**s, **kw}


def data(*sessions, **journey):
    return {"journey": journey, "sessions": [{"session": i, "error": None, "steps": s} for i, s in enumerate(sessions, 1)]}


# --- re-test and certificate gate ------------------------------------------------------------------------------------

def test_crashed_retest_is_not_a_pass(tmp_path):
    run = fixed_run(tmp_path)
    workflow.retest(run, make_run(tmp_path / "new", errors=["checkout: site down"], tested=[]))
    assert workflow.load(run)["findings"][0]["retest"]["result"] == "inconclusive"
    assert any("inconclusive" in b for b in workflow.gate_blockers(workflow.load(run)))


def test_retest_passes_only_when_the_check_ran(tmp_path):
    run = fixed_run(tmp_path)
    workflow.retest(run, make_run(tmp_path / "new"))
    assert workflow.load(run)["findings"][0]["retest"]["result"] == "passed"
    assert ledger.verify(run) == (True, [])


def test_reworded_pattern_found_in_retest_becomes_a_candidate(tmp_path):
    run = fixed_run(tmp_path)
    workflow.retest(run, make_run(tmp_path / "new", [finding(key="i hate saving")]))
    doc = workflow.load(run)
    assert [f["status"] for f in doc["findings"]] == ["accepted", "candidate"]
    assert "F-002 has not been reviewed" in workflow.gate_blockers(doc)


def test_llm_finding_needs_llm_in_the_retest(tmp_path):
    run = fixed_run(tmp_path, detector="wording_llm")
    workflow.retest(run, make_run(tmp_path / "new"))
    assert workflow.load(run)["findings"][0]["retest"]["result"] == "inconclusive"


def test_capture_error_and_unchecked_patterns_block(tmp_path):
    run = make_run(tmp_path / "run", errors=["checkout: step 1 failed"])
    blockers = workflow.gate_blockers(workflow.load(run))
    assert any("capture problem" in b for b in blockers)
    assert any("Nagging has not been checked" in b for b in blockers)


@pytest.mark.parametrize("sev,blocked", [("Critical", True), ("Major", True), ("Minor", False)])
def test_observation_the_client_keeps(tmp_path, sev, blocked):
    run = make_run(tmp_path / "run", [finding(sev=sev)])
    check_rest_by_hand(run)
    workflow.review(run, "F-001", True, "checked", "asha")
    assert workflow.gate_blockers(workflow.load(run))  # no client decision yet, even when Minor
    workflow.client_decide(run, "F-001", "accepted", "we like it", "client")
    assert bool(workflow.gate_blockers(workflow.load(run))) is blocked


def test_new_decision_or_review_discards_the_old_retest(tmp_path):
    run = fixed_run(tmp_path)
    workflow.retest(run, make_run(tmp_path / "new"))
    workflow.client_decide(run, "F-001", "fixed", "", "client")
    assert workflow.load(run)["findings"][0]["retest"] is None
    workflow.review(run, "F-001", True, "looked again", "asha")
    assert workflow.load(run)["findings"][0]["client_decision"] is None


def test_manual_finding_needs_a_manual_recheck(tmp_path):
    run = make_run(tmp_path / "run")
    workflow.manual_check(run, "nagging", "found", "5 prompts in one visit", "asha")
    workflow.client_decide(run, "F-001", "fixed", "", "client")
    workflow.retest(run, make_run(tmp_path / "new"))
    assert workflow.load(run)["findings"][0]["retest"]["result"] == "inconclusive"
    workflow.recheck(run, "F-001", True, "one prompt now", "asha")
    workflow.retest(run, make_run(tmp_path / "new2"))  # must not undo the person's check
    check_rest_by_hand(run)
    assert workflow.gate_blockers(workflow.load(run)) == []


def test_detect_does_not_erase_reviews(tmp_path):
    run = make_run(tmp_path / "run", [finding()])
    workflow.review(run, "F-001", True, "checked", "asha")
    with pytest.raises(ValueError, match="erase"):
        workflow.detect(run)


def test_certificate_states_only_what_was_checked(tmp_path):
    run = make_run(tmp_path / "run")
    with pytest.raises(RuntimeError):
        documents.certificate(run, "Shop Ltd")
    check_rest_by_hand(run)
    html = documents.certificate(run, "Shop Ltd").read_text(encoding="utf-8")
    assert "2026-12-20" in html  # 20:00 UTC on the 19th is the 20th in India
    assert "review by asha" in html and "12-31" not in html


def test_changed_evidence_blocks_the_certificate(tmp_path):
    run = make_run(tmp_path / "run")
    check_rest_by_hand(run)
    (run / "evidence" / "checkout" / "journey.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="evidence ledger"):
        documents.certificate(run, "Shop Ltd")


# --- ledger and record -----------------------------------------------------------------------------------------------

def test_ledger_edge_cases(tmp_path):
    assert ledger.verify(tmp_path)[0] is False  # no ledger at all
    f = tmp_path / "x"
    for text in "ABA":
        f.write_text(text, encoding="utf-8")
        ledger.append(tmp_path, [f])
    assert ledger.verify(tmp_path) == (True, [])
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "extra.png").write_bytes(b"x")
    assert "not recorded" in ledger.verify(tmp_path)[1][0]


def test_record_message_does_not_vouch_for_an_unknown_signer(tmp_path):
    priv, key_id, pub = record.load_or_create_key(tmp_path / "k")
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"public_key": pub, "signature": record._b64(priv.sign(record.canonical({"a": 1}))),
                             "facts": {"a": 1}}), encoding="utf-8")
    assert "NOT prove who" in record.verify(p)[1]
    other = record.load_or_create_key(tmp_path / "k2")[2]
    assert record.verify(p, other)[0] is False
    p.write_text("not json", encoding="utf-8")
    assert record.verify(p)[0] is False


# --- extraction and detectors ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("label,kind", [
    ("Order total", "total"), ("Total (incl. of all taxes)", "total"), ("Total MRP", "discount"), ("Total savings", "discount"),
    ("Total GST", "tax"), ("Platform fee", "fee"), ("Delivery charges", "shipping"), ("Fast charger", "item"),
    ("Platform heels", "item"), ("Sub total", "subtotal")])
def test_price_labels(label, kind):
    assert extract.classify(label) == kind


def test_amount_on_the_next_line():
    rows = extract.parse_prices("Cotton shirt\n₹599\n₹999\nConvenience fee\n₹29\nTotal\n₹628/-")
    assert [(r["label"], r["amount"]) for r in rows] == [("Convenience fee", 29.0), ("Total", 628.0)]


def test_drip_pricing_with_two_line_rows():
    d = data([step(1, "Total\n₹500"), step(2, "Convenience fee\n₹29\nTotal\n₹529")])
    assert [f["pattern"] for f in detectors.drip_pricing("j", d)] == ["drip_pricing"]


def test_timer_formats():
    assert extract.parse_urgency("Sale ends in\n09:59")["timers"][0]["seconds"] == 599
    assert extract.parse_urgency("Deal ends in\n02\nHrs\n45\nMins\n10\nSecs")["timers"][0]["seconds"] == 9910
    assert extract.parse_urgency("Offer ends at 10:30 pm")["timers"] == []


@pytest.mark.parametrize("ticking,expected", [(True, 1), (False, 0)])
def test_only_running_timers_count_as_reset(ticking, expected):
    def s(at):
        u = {"timers": [{"text": "Offer ends 10:30", "seconds": 630, "ticking": ticking}], "stock_claims": []}
        return step(1, urgency=u, captured_at=at)
    assert len(detectors.false_urgency("j", data([s(0)], [s(20)]))) == expected


def test_helpline_in_footer_is_not_phone_only_cancel():
    def run(text):
        return detectors.subscription_trap("j", data([step(1, phase="subscribe"), step(2, text, phase="cancel")]))
    assert run("Membership cancelled.\nHelpline 1800 123 456") == []
    assert len(run("To cancel, please call 1800 123 456")) == 1


def box(label, **kw):
    return {"id": None, "type": "checkbox", "checked": True, "default_checked": True, "label": label, "visible": True, **kw}


def test_checkbox_rules():
    def patterns(*boxes, touched=()):
        return [f["pattern"] for f in detectors.preticked("j", data([step(1, checkboxes=list(boxes), touched_ids=list(touched))]))]
    assert patterns(box("I accept the data protection policy")) == ["preticked_consent"]
    assert patterns(box("Add screen protection plan")) == ["basket_sneaking"]
    assert patterns(box("दान जोड़ें"), box("ऑफ़र भेजें")) == ["preticked_consent"] * 2
    assert patterns(box("A", id="c=1"), box("B", id="c=2"), touched=["c=1"]) == ["preticked_consent"]


def test_basket_ignores_counters_and_matches_whole_words():
    def titles(*items):
        return [f["title"] for f in detectors.basket_sneaking("j", data([step(1, cart_items=list(items))]), ["Tea"])]
    assert titles("2", "Tea ₹99") == []
    assert len(titles("Steam iron ₹999")) == 1  # contains the letters "tea"


def test_labels_with_apostrophes_are_not_merged():
    links = [{"tag": "a", "id": None, "text": t} for t in ("No thanks, I don't like deals", "No thanks, I don't want gifts")]
    run = {"j": data([step(1, clickables=links)])}
    assert len(detectors.run_all(run)) == 2


def test_failed_session_counts_as_untested():
    d = data([step(1)])
    assert "confirm_shaming" in detectors.exercised(d)
    d["sessions"][0]["error"] = "boom"
    assert detectors.exercised(d) == set()


# --- capture (real browser, local pages) -----------------------------------------------------------------------------

PAGE = """<!doctype html><meta charset=utf-8><title>Form</title>
<style>.hide{position:absolute;width:0;height:0;opacity:0;margin:0}</style>
<input id=user><label id=lab for=seen>News</label><input type=checkbox id=seen>
<input class=hide type=checkbox id=styled checked><label for=styled>Share my data</label>
<div class=cart-item>Tea <span class=cart-item__qty>1</span></div>
<p id=echo></p><script>user.oninput=()=>{echo.textContent=user.value; fetch('/x?u='+encodeURIComponent(user.value),{method:'POST',body:user.value}).catch(()=>0)}</script>"""


@pytest.fixture(scope="module")
def site():
    class H(BaseHTTPRequestHandler):
        def _send(self):
            body = PAGE.encode()
            self.send_response(403 if self.path.startswith("/blocked") else 200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._send()

        def log_message(self, *a):
            pass
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown()


def test_capture_redacts_secrets_and_reads_styled_controls(site, tmp_path, monkeypatch):
    secret = "s3cret pass/word"
    monkeypatch.setenv("SHOP_TEST_PW", secret)
    good = capture.Journey("form", site, [{"action": "goto", "url": "/"},
                                          {"action": "fill", "selector": "#user", "value": "env:SHOP_TEST_PW"},
                                          {"action": "click", "selector": "#lab"}])
    bad = capture.Journey("blocked", site, [{"action": "goto", "url": "/blocked"}])
    run = tmp_path / "run"
    capture.capture_run([good, bad], run)
    for f in run.rglob("*"):
        if f.is_file() and f.suffix != ".png":
            text = f.read_text(encoding="utf-8")
            assert not [s for s in ("s3cret", "pass/word") if s in text], f
    loaded = capture.load_run(run)
    last = loaded["form"]["sessions"][0]["steps"][-1]
    assert loaded["form"]["sessions"][0]["error"] is None
    assert "seen" in last["touched_ids"]  # clicking the label touches its box
    assert next(c for c in last["checkboxes"] if c["id"] == "styled")["visible"]
    assert len(last["cart_items"]) == 1  # not the nested quantity as well
    assert "HTTP 403" in loaded["blocked"]["sessions"][0]["error"]


@pytest.mark.parametrize("journeys,match", [
    ([capture.Journey("../up", "u", [{"action": "goto", "url": "/"}])], "journey name"),
    ([capture.Journey("a", "u", [{"action": "wait"}]), capture.Journey("A", "u", [{"action": "wait"}])], "unique"),
    ([capture.Journey("a", "u", [{"action": "hover"}])], "unknown action"),
    ([capture.Journey("a", "u", [{"action": "fill", "selector": "#p", "value": "env:PP_NOT_SET"}])], "PP_NOT_SET")])
def test_bad_journeys_fail_before_the_browser_opens(tmp_path, journeys, match):
    with pytest.raises(ValueError, match=match):
        capture.capture_run(journeys, tmp_path / "run")
    assert not (tmp_path / "run").exists()


# --- command line and quick scan -------------------------------------------------------------------------------------

def test_cli_errors_are_one_line(tmp_path):
    with pytest.raises(SystemExit, match="not found"):
        cli.main(["list", str(tmp_path / "nope")])
    run = make_run(tmp_path / "run")
    with pytest.raises(SystemExit, match="no finding F-999"):
        cli.main(["review", str(run), "F-999", "accept", "--reason", "x", "--reviewer", "y"])


def test_quickscan_names_and_addresses(monkeypatch):
    assert quickscan.robots_allows("shop.example")[0] is False
    monkeypatch.setattr(quickscan, "robots_allows", lambda url: (True, "ok"))
    long = "https://shop.example/" + "a" * 80
    journeys, _ = quickscan.journeys_for([long + "1", long + "2", long + "1"])
    assert len({j.name for j in journeys}) == len(journeys) == 2


def test_there_are_13_guideline_patterns():
    assert len(GUIDELINE_PATTERNS) == 13
