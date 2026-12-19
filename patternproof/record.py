"""Our factual self-audit record: facts only, signed with Ed25519, rendered as a static page plus a badge."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import METHODOLOGY_VERSION, capture, documents, ledger, workflow

KEY_DIR = Path(__file__).resolve().parent.parent / "keys"
STATUSES = ("Current", "Changes detected", "Expired", "Withdrawn")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def load_or_create_key(key_dir: Path | None = None) -> tuple[Ed25519PrivateKey, str, str]:
    """Returns (private key, key_id, public key base64). Creates a key on first use. Keep keys/ out of git."""
    key_dir = key_dir or KEY_DIR
    key_dir.mkdir(parents=True, exist_ok=True)
    priv_path = key_dir / "record-signing.pem"
    if priv_path.exists():
        priv = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    else:
        priv = Ed25519PrivateKey.generate()
        priv_path.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
        priv_path.chmod(0o600)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key_id = "pp-" + hashlib.sha256(pub).hexdigest()[:12]
    (key_dir / f"{key_id}.pub").write_text(_b64(pub), encoding="utf-8")
    return priv, key_id, _b64(pub)


def canonical(facts: dict) -> bytes:
    return json.dumps(facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def badge_svg(status: str, url: str) -> str:
    url = escape(url, quote=True)
    live = status in ("Current", "Changes detected")
    text = "Self-audit on record · PatternProof" if live else "Self-audit record not current"
    colour = "#0a7d3b" if status == "Current" else "#c96a00" if live else "#666"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="260" height="28" role="img" aria-label="{text}">'
            f'<a href="{url}"><rect width="260" height="28" rx="5" fill="{colour}"/>'
            f'<text x="130" y="18" fill="#fff" font-family="system-ui,sans-serif" font-size="12" text-anchor="middle">{text}</text>'
            f"</a></svg>")


def publish(run_dir: Path, entity: str, certificate_signed: str, monitoring: str = "Not enabled",
            status: str = "Current", base_url: str = "https://record.example.invalid") -> Path:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    doc = workflow.check_ready(run_dir)
    now = datetime.now(timezone.utc)
    record_id = uuid.uuid4().hex[:12]
    facts = {
        "record_id": record_id, "entity": entity, "status": status,
        "journeys": [{"name": j["name"], "site": j["site"]} for j in documents._journeys(run_dir)],
        "checked_dates": documents._checked_dates(run_dir), "counts": workflow.counts(doc),
        "certificate_signed": certificate_signed, "monitoring": monitoring,
        "methodology_version": METHODOLOGY_VERSION, "detector_versions": doc["detector_versions"],
        "evidence_ledger_head": ledger.head(run_dir),
        "published_at": now.isoformat(timespec="seconds"), "expires_at": (now + timedelta(days=365)).date().isoformat(),
    }
    priv, key_id, pub = load_or_create_key()
    sig = _b64(priv.sign(canonical(facts)))
    out = run_dir / "record"
    out.mkdir(exist_ok=True)
    rec = {"alg": "Ed25519", "key_id": key_id, "public_key": pub, "signature": sig, "facts": facts}
    (out / "record.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    html = documents.env.get_template("record.html.j2").render(f=facts, key_id=key_id, public_key=pub, signature=sig)
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / "badge.svg").write_text(badge_svg(status, f"{base_url}/{record_id}"), encoding="utf-8")
    workflow.audit(run_dir, "system", "record_published", record_id, None, {"status": status})
    ledger.append(run_dir, sorted(out.iterdir()) + [run_dir / workflow.AUDIT_LOG])
    return out


def verify(record_path: Path, trusted_public_key: str | None = None) -> tuple[bool, str]:
    """Without trusted_public_key this proves only that the record is intact, not who signed it."""
    try:
        rec = json.loads(record_path.read_text(encoding="utf-8"))
        pub_bytes = base64.b64decode(trusted_public_key or rec["public_key"], validate=True)
        Ed25519PublicKey.from_public_bytes(pub_bytes).verify(base64.b64decode(rec["signature"]), canonical(rec["facts"]))
    except InvalidSignature:
        return False, "signature does not match the facts"
    except (ValueError, KeyError, TypeError) as exc:
        return False, f"not a readable record or key: {exc}"
    key_id = "pp-" + hashlib.sha256(pub_bytes).hexdigest()[:12]
    if trusted_public_key:
        return True, f"signed by the trusted key {key_id}"
    return True, (f"the facts match the key inside the record ({key_id}), but that does NOT prove who signed it. "
                  "Pass --public-key with the key published by the signer.")
