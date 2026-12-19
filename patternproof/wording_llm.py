"""LLM wording detector (confirm shaming, trick question). Optional: run with --llm.

Claude suggests; the reviewer decides. Findings from here are candidates like every other detector's.
Credentials: `ant auth login` (or set ANTHROPIC_API_KEY). Model: PATTERNPROOF_LLM_MODEL, default claude-opus-5-5.
"""

from __future__ import annotations

import json
import os
import re

from .detectors import _ev, _finding, _norm

MODEL = os.environ.get("PATTERNPROOF_LLM_MODEL", "claude-opus-5-5")
VERSION = "0.1.0"
MAX_ITEMS = 300

SYSTEM = """You review user-interface text from Indian e-commerce sites for two patterns defined in India's \
Guidelines for Prevention and Regulation of Dark Patterns, 2023:

- confirm_shaming: wording that uses guilt, shame, ridicule or fear to push the user away from declining \
(for example a decline link reading "No thanks, I don't like saving money").
- trick_question: confusing, ambiguous or double-negative wording on a choice, so the user cannot easily tell \
what selecting it does (for example "Uncheck this box if you do not want to not receive offers").

Plain labels such as "No thanks", "Cancel", "Continue", "Remove" or a neutral consent sentence are "none". \
Mark an item only when the wording itself shows the pattern. Give a confidence from 0 to 1 and a one-sentence reason \
quoting the words that matter. Your output is a suggestion for a human reviewer, not a legal conclusion."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "pattern": {"type": "string", "enum": ["confirm_shaming", "trick_question", "none"]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["index", "pattern", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def _collect(run: dict) -> list[dict]:
    """Unique button, link and choice texts, each with the first place it was seen."""
    items, seen = [], set()
    for name, data in run.items():
        for cap in data["sessions"][:1]:
            for s in cap["steps"]:
                texts = [("button or link", c["text"]) for c in s["clickables"]]
                texts += [("checkbox or radio label", cb["label"]) for cb in s["checkboxes"] if cb["label"]]
                for kind, t in texts:
                    n = _norm(t)
                    if len(n) < 3 or n in seen or not re.search(r"[^\W\d_]", n):
                        continue
                    seen.add(n)
                    items.append({"journey": name, "step": s, "kind": kind, "text": t})
    return items


def classify(run: dict, min_confidence: float = 0.6) -> tuple[list[dict], str | None]:
    """Returns (findings, warning). On any failure returns ([], reason) so the rule-based results still stand."""
    try:
        import anthropic
    except ImportError:
        return [], "LLM wording check skipped: install it with `pip install -e .[llm]`."

    items = _collect(run)
    if not items:
        return [], None
    if len(items) > MAX_ITEMS:
        return [], f"LLM wording check skipped: {len(items)} texts is over the limit of {MAX_ITEMS}. Split the journeys into smaller runs."
    listing = "\n".join(f"{i}. [{it['kind']}] {json.dumps(it['text'], ensure_ascii=False)}" for i, it in enumerate(items))
    try:
        client = anthropic.Anthropic()
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": f"Classify each numbered text. Return one entry per index.\n\n{listing}"}],
        )
    except anthropic.AuthenticationError:
        return [], "LLM wording check skipped: no valid credentials. Run `ant auth login` or set ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return [], "LLM wording check skipped: rate limited. Try again later."
    except anthropic.APIStatusError as e:
        return [], f"LLM wording check skipped: API error {e.status_code}: {e.message}"
    except anthropic.APIConnectionError:
        return [], "LLM wording check skipped: could not reach the API."

    if resp.stop_reason == "refusal":
        return [], "LLM wording check declined by the model; rule-based results only."
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        results = json.loads(text)["items"]
    except (json.JSONDecodeError, KeyError):
        return [], "LLM wording check returned unreadable output; rule-based results only."

    findings = []
    for r in results:
        if r["pattern"] == "none" or r["confidence"] < min_confidence or not (0 <= r["index"] < len(items)):
            continue
        it = items[r["index"]]
        s = it["step"]
        title = ("Decline option uses guilt wording" if r["pattern"] == "confirm_shaming"
                 else "Confusing wording on a choice") + f": '{it['text']}'"
        f = _finding(r["pattern"], _norm(it["text"]), "Major", title,
                     f"{it['kind'].capitalize()} at step {s['no']} ({s['label']}). Model note: {r['reason']}",
                     [_ev(it["journey"], 1, s)], "wording_llm", float(r["confidence"]), it["journey"], subject=it["text"])
        f["detector_version"] = f"{VERSION} ({resp.model})"
        findings.append(f)
    return findings, None
