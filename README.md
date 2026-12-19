# PatternProof

An open-source toolkit for checking your own shopping site for dark patterns, with evidence.

It replays a user journey in a real browser, records what it saw, and points out possible dark patterns from India's
Guidelines for Prevention and Regulation of Dark Patterns, 2023. A person then decides what is real, the site is fixed, and the
tool checks again.

**capture evidence → detect candidates → a person reviews → fix → re-test → report and draft certificate**

Why now: from 1 January 2027, Rule 4(15) of the Consumer Protection (E-Commerce) Rules, 2020 (as amended in 2026) requires every
e-commerce entity to run a yearly self-audit for dark patterns and display a certificate.

> **Please read before relying on it**
> - This is an early version. It has been tested on the included demo shop, **not yet on real shopping sites**. Expect false alarms and misses.
> - It is **not legal advice**. The certificate is a draft template that no lawyer has approved. Have your own lawyer review it before anyone signs.
> - "No findings" never means a site is free of dark patterns. It means these checks found nothing in the journeys you ran.
> - Only run it on sites you own or have permission to test.

## Setup

Needs Python 3.12 or newer.

```bash
git clone https://github.com/ShaswataTripathy/patternproof.git
cd patternproof
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium
```

## Try the demo

```bash
pp demo --session-gap 3
```

It runs everything on a local demo shop (`fixtures/shop`) with two variants: **dark**, with planted patterns, and **clean**.
The demo finds 12 candidates on the dark one, accepts them, treats the clean one as the fix, re-tests, and writes the documents to
`runs/<timestamp>-demo/`. The review and the manual checks are simulated.

| File | What it is |
| --- | --- |
| `evidence/` | Screenshot, page copy and parsed signals per step, plus a network log without cookies, auth headers, form data or bodies |
| `retests/` | The same evidence for each re-test |
| `ledger.json` | A chained SHA-256 hash of every file |
| `findings.json`, `audit_log.jsonl` | Findings with every decision, and a log of who changed what |
| `report-draft.html/.pdf` | Includes unreviewed candidates. Internal only |
| `report.html/.pdf` | Confirmed observations only |
| `certificate-for-client-signature.html/.pdf` | Draft certificate. Made only when the gate below passes |
| `record/` | Signed facts (`record.json`), a static page and a badge |

To see the shop yourself, run `pp serve` and open `http://127.0.0.1:8765/dark/` and `/clean/`.

## Commands

| Command | Does |
| --- | --- |
| `pp quickscan https://…` | Quick look at public pages. Honours robots.txt and loads each page twice |
| `pp capture my-journeys/` | Runs your journeys in fresh browser sessions and saves the evidence |
| `pp detect <run> [--llm]` | Finds candidates |
| `pp list <run>` | Lists findings and what has not been checked yet |
| `pp review <run> F-001 accept --reason "…" --reviewer you` | Accepts or rejects a candidate |
| `pp manual <run> nagging none --note "…" --reviewer you` | Records a person's check of a pattern (`none` or `found`) |
| `pp decide <run> F-001 fixed --by owner` | The site owner's decision: `fixed`, or `accepted` (keep it, with `--reason`) |
| `pp retest <run> my-journeys/` | Runs the journeys again. Fixed observations become `passed`, `still_present` or `inconclusive` |
| `pp recheck <run> F-001 passed --note "…" --reviewer you` | A person re-tests what the tool cannot |
| `pp report <run> --entity "…" [--draft]` | Writes the report |
| `pp certificate <run> --entity "…"` | Writes the draft certificate, if the gate passes |
| `pp record <run> --entity "…" --certificate-signed "…"` | Writes the signed record, page and badge |
| `pp verify <run>`, `pp verify-record record.json` | Integrity checks |
| `pp lint [paths]` | Looks for words that overclaim, such as "approved" or "compliant" |

## What it checks

| Pattern | How |
| --- | --- |
| Drip pricing | Charges first shown after the order total |
| Basket sneaking | Basket lines the journey never added, and pre-ticked paid add-ons |
| False urgency | Countdowns that restart for a new visitor, and stock claims that never change |
| Subscription trap | Steps to cancel compared with steps to subscribe, and cancelling only by phone |
| Confirm shaming, trick question | English wording rules, or the optional AI check |
| Pre-ticked consent | Boxes ticked before the user touched them (an extra, not one of the 13) |
| Forced action, interface interference, bait and switch, disguised ads, nagging, SaaS billing, rogue malware | **By hand**, with `toolkit/checklist-13-patterns.csv` and `pp manual` |

## The certificate gate

The certificate and record stay blocked until:

- every capture finished without errors, and the evidence ledger verifies
- all 13 patterns were checked, by a detector that really ran or by a person
- every candidate was reviewed, and every confirmed observation has a decision
- every Critical or Major observation was fixed and passed its re-test. Choosing to keep one is not enough

## Writing a journey

A journey is a JSON file with a list of steps: `goto`, `click`, `check`, `uncheck`, `fill`, `select` or `wait`.
See `journeys/dark/checkout.json`.

- `site`: the address to start from. `{shop}` means the demo shop.
- `expected_items`: what the user really adds to the basket. Needed for basket sneaking.
- `"sessions": 2`: lets the urgency check compare two visitors.
- `"phase": "subscribe"` or `"cancel"` on steps: needed for the subscription trap check.

Stop before paying, and use test accounts.

**Never write a password in a journey file.** Use `"value": "env:SHOP_TEST_PW"` and set that environment variable. The value is
masked in screenshots and removed from the saved text, page copies and network log. Other personal data on the page is **not** removed.

## Optional AI wording check

Off by default. It sends button, link and checkbox texts from the pages to the Claude API, which costs money.

```bash
pip install -e ".[llm]"
export ANTHROPIC_API_KEY=…
pp detect <run> --llm
```

Set `PATTERNPROOF_LLM_MODEL` to choose another model. If the call fails, the rule-based results still stand.

## Known limits

- Websites only, no mobile apps. Command line only.
- A re-test does not confirm that it ran on the same site with the same steps. The reviewer has to check that.
- Anyone who can edit a run folder can rebuild its ledger. The ledger proves something only if its head hash is also kept elsewhere.
- `verify-record` proves who signed a record only with `--public-key`. Signing keys are made in `keys/`, which git ignores. Never share them.

## Contributing

Bug reports are very welcome, above all false alarms and misses on real sites. Please leave out personal data, and don't name
a company as breaking the law.

Run the tests with `pytest`.

## Licence

[Apache 2.0](LICENSE)
