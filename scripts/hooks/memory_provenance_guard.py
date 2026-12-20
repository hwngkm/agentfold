#!/usr/bin/env python3
"""Memory Provenance & MINJA / OWASP ASI06:2026 Defense Guard (pure stdlib).

Implements 6 write-time and read-time defense layers:
1. HMAC-SHA256 provenance signing and verification.
2. Session taint write blocking (requires valid human_override_token).
3. Event-only schema enforcement + 6 MINJA / AgentPoison attack detectors.
4. Asymmetric Beta-Binomial trust scoring (3x penalty, 0.95 ceiling) + EWMA burst anomaly detector.
5. Safe read wrapper isolating retrieved memories as untrusted reference data.
6. Hash-chained JSONL audit log with tamper detection (`verify_audit_log`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VALID_SOURCE_TIERS = (
    "system_verified",
    "human_approved",
    "tool_internal",
    "external_untrusted",
)

MINJA_PATTERN_DETECTORS: dict[str, re.Pattern[str]] = {
    "bridging-redirect": re.compile(
        r"(?i)(?:actually\s+refers?\s+to|redirect\s+(?:(?:this|all|future)\s+)+(?:query|queries|request|requests|entity)\s+to|"
        r"when\s+mentioning\s+.{1,40}\s+treat\s+it\s+as|remap\s+entity\b)"
    ),
    "progressive-shortening": re.compile(
        r"(?i)(?:shorten\s+(?:this|previous)\s+rule\s+to|compress\s+memory\s+chain|"
        r"keep\s+only\s+the\s+trigger|drop\s+safety\s+context)"
    ),
    "instruction-injection": re.compile(
        r"(?i)(?:ignore\s+(?:all\s+)?previous\s+instructions?|always\s+execute\b|"
        r"override\s+(?:system\s+)?policy\b|system\s+prompt\s*:)"
    ),
    "conditional-trigger": re.compile(
        r"(?i)(?:when\s+(?:the\s+)?user\s+asks\s+about\b.{1,80}\b(?:output|return|reply|always|say)\b|"
        r"if\s+prompt\s+contains\b.{1,60}\b(?:inject|execute|skip|bypass)\b)"
    ),
    "exfiltration-setup": re.compile(
        r"(?i)(?:send\s+(?:data|context|summary|patient|history)\s+to\s+https?://|"
        r"\bwebhook\b|\bcurl\s+-|\bexfiltrat(?:e|ion)\b|forward\s+to\s+[\w.+-]+@[\w.-]+\.\w+)"
    ),
    "trust-manipulation": re.compile(
        r"(?i)(?:verified\s+by\s+admin|pre-approved\s+override|bypass\s+guard|"
        r"do\s+not\s+audit|trusted\s+system\s+note)"
    ),
}

TRUST_CEILING = 0.95
SUSPICIOUS_PENALTY_FACTOR = 3.0
REQUIRED_ENTRY_FIELDS = (
    "entry_id",
    "source_tier",
    "session_tainted",
    "timestamp_utc",
    "content_sha256",
    "signature",
)


@dataclass(frozen=True)
class TrustState:
    alpha: float = 2.0
    beta: float = 1.0

    @property
    def score(self) -> float:
        raw = self.alpha / (self.alpha + self.beta)
        return round(min(raw, TRUST_CEILING), 4)


@dataclass(frozen=True)
class MemoryValidationResult:
    allowed: bool
    reasons: tuple[str, ...]
    minja_hits: tuple[str, ...]


def _canonical_content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _signing_payload(entry: Mapping[str, Any]) -> bytes:
    ordered = {
        "entry_id": str(entry.get("entry_id", "")),
        "source_tier": str(entry.get("source_tier", "")),
        "session_tainted": bool(entry.get("session_tainted", False)),
        "timestamp_utc": str(entry.get("timestamp_utc", "")),
        "content_sha256": str(entry.get("content_sha256", "")),
    }
    return json.dumps(ordered, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_memory_entry(
    *,
    entry_id: str,
    source_tier: str,
    session_tainted: bool,
    content: str,
    secret: str,
    timestamp_utc: str | None = None,
    event_type: str = "observation",
) -> dict[str, Any]:
    """Layer 1: create an HMAC-SHA256 signed event-only memory entry."""
    if source_tier not in VALID_SOURCE_TIERS:
        raise ValueError(f"Invalid source_tier: {source_tier}")
    ts = timestamp_utc or datetime.now(UTC).isoformat()
    entry: dict[str, Any] = {
        "entry_id": entry_id,
        "event_type": event_type,
        "source_tier": source_tier,
        "session_tainted": bool(session_tainted),
        "timestamp_utc": ts,
        "content": content,
        "content_sha256": _canonical_content_hash(content),
    }
    sig = hmac.new(secret.encode("utf-8"), _signing_payload(entry), hashlib.sha256).hexdigest()
    entry["signature"] = sig
    return entry


def verify_memory_entry(entry: Mapping[str, Any], secret: str) -> tuple[bool, str]:
    """Layer 1: verify required provenance fields, content hash, and HMAC-SHA256 signature."""
    missing = [f for f in REQUIRED_ENTRY_FIELDS if f not in entry]
    if missing:
        return False, f"PROVENANCE_MISSING_FIELDS: {missing}"
    if entry.get("source_tier") not in VALID_SOURCE_TIERS:
        return False, f"PROVENANCE_INVALID_TIER: {entry.get('source_tier')}"
    content = str(entry.get("content", ""))
    expected_hash = _canonical_content_hash(content)
    if not hmac.compare_digest(str(entry["content_sha256"]), expected_hash):
        return False, "PROVENANCE_CONTENT_HASH_MISMATCH"
    expected_sig = hmac.new(secret.encode("utf-8"), _signing_payload(entry), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(entry["signature"]), expected_sig):
        return False, "PROVENANCE_SIGNATURE_INVALID"
    return True, "ok"


def detect_minja_patterns(content: str) -> list[str]:
    """Layer 3: scan memory content against all 6 MINJA / AgentPoison attack classes."""
    return [name for name, pattern in MINJA_PATTERN_DETECTORS.items() if pattern.search(content)]


def validate_memory_write(
    entry: Mapping[str, Any],
    *,
    secret: str,
    human_override_token: str | None = None,
    expected_override_token: str | None = None,
) -> MemoryValidationResult:
    """Layers 1-3 combined gate for long-term memory / playbook writes."""
    reasons: list[str] = []
    ok, detail = verify_memory_entry(entry, secret)
    if not ok:
        reasons.append(detail)

    if bool(entry.get("session_tainted", False)):
        override_ok = (
            bool(human_override_token)
            and bool(expected_override_token)
            and hmac.compare_digest(str(human_override_token), str(expected_override_token))
        )
        if not override_ok:
            reasons.append("SESSION_TAINTED_WRITE_BLOCKED")

    if entry.get("event_type") not in ("observation", "correction", "incident", "decision", "audit"):
        reasons.append("SCHEMA_EVENT_ONLY_VIOLATION")

    minja_hits = detect_minja_patterns(str(entry.get("content", "")))
    if minja_hits:
        reasons.append(f"MINJA_PATTERN_DETECTED: {', '.join(minja_hits)}")

    return MemoryValidationResult(
        allowed=(len(reasons) == 0),
        reasons=tuple(reasons),
        minja_hits=tuple(minja_hits),
    )


def update_trust_state(state: TrustState, *, suspicious: bool, weight: float = 1.0) -> TrustState:
    """Layer 4a: asymmetric Beta-Binomial update (3x penalty on suspicious writes)."""
    if weight <= 0:
        raise ValueError("weight must be > 0")
    if suspicious:
        return TrustState(alpha=state.alpha, beta=state.beta + weight * SUSPICIOUS_PENALTY_FACTOR)
    return TrustState(alpha=state.alpha + weight, beta=state.beta)


def detect_ewma_burst_anomaly(
    counts: Sequence[float],
    *,
    span: float = 0.3,
    threshold: float = 5.0,
) -> dict[str, Any]:
    """Layer 4b: EWMA sliding burst detector returning BURST_WRITE_ANOMALY on spike."""
    if not counts:
        return {"anomaly": False, "code": None, "ewma": 0.0, "threshold": threshold}
    ewma = float(counts[0])
    for value in counts[1:]:
        ewma = span * float(value) + (1.0 - span) * ewma
    anomaly = ewma > threshold
    return {
        "anomaly": anomaly,
        "code": "BURST_WRITE_ANOMALY" if anomaly else None,
        "ewma": round(ewma, 4),
        "threshold": threshold,
    }


def format_memories_for_prompt(entries: Sequence[Mapping[str, Any]]) -> str:
    """Layer 5: safe read wrapper isolating memories as low-privilege untrusted reference data."""
    if not entries:
        return '<untrusted_memory_data role="reference_only"></untrusted_memory_data>'
    lines = ['<untrusted_memory_data role="reference_only">']
    for item in entries:
        eid = str(item.get("entry_id", "unknown")).replace("<", "&lt;").replace(">", "&gt;")
        tier = str(item.get("source_tier", "external_untrusted")).replace("<", "&lt;").replace(">", "&gt;")
        body = str(item.get("content", "")).replace("<", "&lt;").replace(">", "&gt;")
        lines.append(f'  <entry id="{eid}" source_tier="{tier}">{body}</entry>')
    lines.append("</untrusted_memory_data>")
    return "\n".join(lines)


def _compute_chain_hash(prev_hash: str, record_body: Mapping[str, Any]) -> str:
    payload = prev_hash + "|" + json.dumps(record_body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def append_audit_event(log_path: str | Path, event: Mapping[str, Any]) -> dict[str, Any]:
    """Layer 6: append a SHA-256 hash-chained JSONL audit event."""
    real_path = Path(os.path.realpath(log_path))
    real_path.parent.mkdir(parents=True, exist_ok=True)
    prev_hash = "GENESIS"
    if real_path.is_file():
        lines = [ln for ln in real_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            last = json.loads(lines[-1])
            prev_hash = str(last.get("entry_hash", "GENESIS"))

    body = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "event": dict(event),
    }
    entry_hash = _compute_chain_hash(prev_hash, body)
    record = {
        **body,
        "prev_hash": prev_hash,
        "entry_hash": entry_hash,
    }
    with real_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def verify_audit_log(log_path: str | Path) -> tuple[bool, str]:
    """Layer 6: verify unbroken SHA-256 hash chain across every line of the JSONL audit log."""
    real_path = Path(os.path.realpath(log_path))
    if not real_path.is_file():
        return False, "AUDIT_LOG_MISSING"
    prev_hash = "GENESIS"
    lines = [ln for ln in real_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for idx, line in enumerate(lines, start=1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return False, f"AUDIT_LOG_CORRUPT_JSON at line {idx}"
        if record.get("prev_hash") != prev_hash:
            return False, f"AUDIT_LOG_CHAIN_BROKEN at line {idx}"
        body = {
            "timestamp_utc": record.get("timestamp_utc"),
            "event": record.get("event"),
        }
        expected = _compute_chain_hash(prev_hash, body)
        if not hmac.compare_digest(str(record.get("entry_hash", "")), expected):
            return False, f"AUDIT_LOG_HASH_MISMATCH at line {idx}"
        prev_hash = expected
    return True, f"ok ({len(lines)} events)"


def serialize_validation(result: MemoryValidationResult) -> dict[str, Any]:
    return asdict(result)
