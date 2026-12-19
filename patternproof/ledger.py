"""Tamper-evident evidence ledger: every file is hashed and the hashes are chained, so a later change to any file is detectable.

Limit: someone who can edit the folder can also rebuild the whole ledger. The head hash proves something only once it is held
elsewhere, such as in the signed record or the signed certificate.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

LEDGER = "ledger.json"
GENESIS = "0" * 64


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _chain(prev: str, rel: str, digest: str) -> str:
    return hashlib.sha256(f"{prev}|{rel}|{digest}".encode()).hexdigest()


def _load(run_dir: Path) -> list[dict]:
    p = run_dir / LEDGER
    return json.loads(p.read_text(encoding="utf-8"))["entries"] if p.exists() else []


def write_text(path: Path, text: str) -> None:
    """Write through a temporary file, so a crash cannot leave a half-written file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _save(run_dir: Path, entries: list[dict]) -> None:
    doc = {"head": entries[-1]["chain_hash"] if entries else GENESIS, "entries": entries}
    write_text(run_dir / LEDGER, json.dumps(doc, indent=2))


def append(run_dir: Path, files: list[Path]) -> str:
    """Add files to the chain (in the order given; files unchanged since their last entry are skipped). Returns the head hash."""
    entries = _load(run_dir)
    latest = {e["path"]: e["sha256"] for e in entries}
    prev = entries[-1]["chain_hash"] if entries else GENESIS
    for f in files:
        rel = f.relative_to(run_dir).as_posix()
        digest = _sha256_file(f)
        if latest.get(rel) == digest:
            continue
        prev = _chain(prev, rel, digest)
        entries.append({"path": rel, "sha256": digest, "prev_hash": entries[-1]["chain_hash"] if entries else GENESIS,
                        "chain_hash": prev, "added_at": datetime.now(timezone.utc).isoformat()})
        latest[rel] = digest
    _save(run_dir, entries)
    return prev


def add_tree(run_dir: Path, subdir: Path | None = None) -> str:
    root = subdir or run_dir
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != LEDGER)
    return append(run_dir, files)


def head(run_dir: Path) -> str:
    entries = _load(run_dir)
    return entries[-1]["chain_hash"] if entries else GENESIS


def verify(run_dir: Path) -> tuple[bool, list[str]]:
    """Re-hash every listed file and re-compute the chain. Returns (ok, problems)."""
    entries = _load(run_dir)
    if not entries:
        return False, [f"no evidence ledger in {run_dir}"]
    problems: list[str] = []
    if json.loads((run_dir / LEDGER).read_text(encoding="utf-8")).get("head") != entries[-1]["chain_hash"]:
        problems.append("ledger head does not match its last entry")
    prev = GENESIS
    latest: dict[str, str] = {}
    for e in entries:
        if e["prev_hash"] != prev:
            problems.append(f"chain broken before {e['path']}")
        prev = _chain(prev, e["path"], e["sha256"])
        if prev != e["chain_hash"]:
            problems.append(f"chain hash mismatch at {e['path']}")
        latest[e["path"]] = e["sha256"]
    for rel, digest in latest.items():
        f = run_dir / rel
        if not f.exists():
            problems.append(f"missing file {rel}")
        elif _sha256_file(f) != digest:
            problems.append(f"file changed since it was recorded: {rel}")
    for folder in ("evidence", "retests"):
        for f in sorted((run_dir / folder).rglob("*")):
            if f.is_file() and f.relative_to(run_dir).as_posix() not in latest:
                problems.append(f"file not recorded in the ledger: {f.relative_to(run_dir).as_posix()}")
    return (not problems), problems
