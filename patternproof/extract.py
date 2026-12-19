"""Turn a page's visible text into structured signals: price rows, timers, stock claims."""

from __future__ import annotations

import re

_AMOUNT = (r"(?:\u20b9|Rs\.?\s?|INR\s?)\s*(?P<amt>\d[\d,]*(?:\.\d{1,2})?)"
           r"\s*(?:/-)?\s*(?:/\s*(?:mo|month|yr|year))?\s*$")
PRICE_RE = re.compile(r"^(?P<label>.*?)[\s:\-\u2013+]*" + _AMOUNT, re.IGNORECASE)

_SUBTOTAL = re.compile(r"sub-?\s?total", re.I)
_DISCOUNT = re.compile(r"discount|you save|saving|coupon|\bmrp\b", re.I)
_TOTAL = re.compile(r"\btotal\b|amount payable|to pay\b|you pay", re.I)
_CHARGES = [
    ("tax", re.compile(r"\bgst\b|\btax", re.I)),
    ("shipping", re.compile(r"\bdeliver|\bshipping\b", re.I)),
    ("fee", re.compile(r"\bfees?\b|\bcharges?\b|\bhandling\b|\bconvenience\b|\bsurcharge\b|\bpackaging\b|\bpacking\b", re.I)),
]
# "Total GST" is a charge; "Total (incl. of all taxes)" is the order total.
_TOTAL_OF_CHARGE = re.compile(r"\btotal\s+(?:gst|tax(?:es)?|delivery|shipping|fees?|charges?|handling|packaging)\b", re.I)
_OTHER_PRICE = re.compile(r"\bprice\b|\boffer\b|\bwas\b", re.I)
CHARGE_KINDS = {"fee", "shipping", "tax"}


def classify(label: str) -> str:
    if _SUBTOTAL.search(label):
        return "subtotal"
    if _DISCOUNT.search(label):
        return "discount"
    if _TOTAL.search(label) and not _TOTAL_OF_CHARGE.search(label):
        return "total"
    for kind, rx in _CHARGES:
        if rx.search(label):
            return kind
    return "discount" if _OTHER_PRICE.search(label) else "item"


def _lines(text: str) -> list[str]:
    return [line for raw in text.splitlines() if (line := " ".join(raw.split()))]


def parse_prices(text: str) -> list[dict]:
    """Rows of label + amount. Handles 'Delivery ₹49' and a label on one line with its amount on the next.

    A two-line row is kept only when the label names a total or a charge. Otherwise every product card
    ("Cotton shirt", "₹599") would look like a basket line.
    """
    rows = []
    prev = ""
    for line in _lines(text):
        m = PRICE_RE.match(line)
        if m:
            label = m["label"].strip(" :-\u2013+")
            split = not label
            if split:
                label = prev.strip(" :-\u2013+")
            kind = classify(label) if label else "item"
            if label and len(label) <= 120 and not (split and kind == "item"):
                rows.append({"label": label, "amount": float(m["amt"].replace(",", "")), "kind": kind})
        # An amount never labels the amount after it (sale price followed by a struck-through price).
        prev = "" if m else line
    return rows


TIMER_RE = re.compile(r"(?<![\d:])(?:(\d{1,3}):)?(\d{1,2}):(\d{2})(?![\d:])(?!\s*(?:am|pm)\b)", re.I)
UNIT_TIMER_RE = re.compile(
    r"(?:(\d{1,3})\s*(?:d|days?)\W{0,3})?(\d{1,2})\s*(?:h|hrs?|hours?)\W{0,3}(\d{1,2})\s*(?:m|mins?|minutes?)"
    r"\W{0,3}(\d{1,2})\s*(?:s|secs?|seconds?)\b", re.I)
URGENCY_WORDS = re.compile(r"\b(?:ends?|ending|left|hurry|expires?|offer|sale|deal|only|remaining|countdown)\b", re.I)
STOCK_RE = re.compile(r"only\s+\d+\s+left|\d+\s+(?:people|others|users)\s+(?:are\s+)?(?:viewing|looking|bought)|selling fast|almost gone", re.I)


def _seconds(m: re.Match) -> int:
    a, b, c = m.groups()
    return int(a or 0) * 3600 + int(b) * 60 + int(c)


def parse_urgency(text: str) -> dict:
    """Timers and stock claims. A clock time such as 'ends at 10:30' is also returned here: only the capture step, which
    reads the page twice, can tell a running countdown from a fixed time (see `ticking` in capture.py)."""
    timers, stock = [], []
    lines = _lines(text)
    for i, line in enumerate(lines):
        # A bare "09:59" takes its meaning from the line above ("Sale ends in").
        context = f"{lines[i - 1]} {line}" if i and not re.search(r"[^\W\d_]", line) else line
        m = TIMER_RE.search(line)
        if m and URGENCY_WORDS.search(context):
            timers.append({"text": context, "seconds": _seconds(m)})
        if STOCK_RE.search(line):
            stock.append(line)
    # "02 Hrs 45 Mins 10 Secs" is often laid out with one element, so one line, per number.
    flat = " ".join(lines)
    for m in UNIT_TIMER_RE.finditer(flat):
        context = flat[max(0, m.start() - 60):m.end()]
        if URGENCY_WORDS.search(context):
            d, h, mi, s = (int(x or 0) for x in m.groups())
            timers.append({"text": context, "seconds": d * 86400 + h * 3600 + mi * 60 + s})
    return {"timers": timers, "stock_claims": stock}


def timer_key(timer: dict) -> str:
    """The wording around a timer without its digits, used to match the same timer in two readings."""
    return re.sub(r"[\d\s:]+", " ", timer["text"]).strip().lower()
