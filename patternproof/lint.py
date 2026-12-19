"""Banned-word check: no generated page, report, badge or template may claim certification or compliance."""

from __future__ import annotations

import re
from pathlib import Path

BANNED = [
    r"certified", r"certifies", r"compliant", r"approved", r"guaranteed?", r"government[- ]recogni[sz]ed",
    r"statutory auditor", r"dark[- ]pattern[- ]free", r"verified safe",
]
BANNED_RE = re.compile(r"\b(" + "|".join(BANNED) + r")\b", re.I)
SCANNED = {".html", ".j2", ".svg", ".md", ".json", ".txt"}


def scan_text(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in BANNED_RE.finditer(text)})


def scan(paths: list[Path]) -> list[tuple[Path, int, str]]:
    hits = []
    for root in paths:
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.suffix in SCANNED]
        for f in files:
            if f.name in ("network.har", "capture.json", "ledger.json") or f.parent.name.startswith("session-"):
                continue  # captured third-party content is evidence, not our wording
            for no, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for word in scan_text(line):
                    hits.append((f, no, word))
    return hits
