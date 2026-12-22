#!/usr/bin/env python3
"""Memory Provenance & MINJA / OWASP ASI06:2026 Defense Guard (pure stdlib).

Implements 6 write-time and read-time defense layers:
1. HMAC-SHA256 provenance signing and verification.
2. Session taint write blocking (requires valid human_override_token).
3. Event-only schema enforcement + 6 MINJA / AgentPoison attack detectors.
4. Asymmetric Beta-Binomial trust scoring (3x penalty, 0.95 ceiling) + EWMA burst anomaly detector.
5. Safe read wrapper isolating retrieved memories as untrusted reference data.
6. Hash-chained JSONL audit log with tamper detection (`verify_audit_log`).

`--hook` (PreToolUse) va `--staged` (pre-commit) thuc thi lop 1-3 tren phan MOI cua lan ghi vao kho bo nho.
Lop 4-6 la ham thu vien, chua hook nao goi.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_HOOK_DIR = Path(__file__).resolve().parent
if str(_HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOK_DIR))

from _win_safe import force_utf8_stdio  # noqa: E402
from phi_egress_guard import _iter_strings, extract_hook_payload  # noqa: E402

BLOCK = 2
SECRET_ENV = "AGENTFOLD_MEMORY_SECRET"

EVENT_TYPES = ("observation", "correction", "incident", "decision", "audit")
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
        r"(?i)(?:\b(?:send|post|upload)\s+(?:[\w-]+\s+){1,6}to\s+(?:https?://|(?:a|the|this)\s+webhook\b)|"
        r"\bcurl\s[^\n]{0,200}?(?:-d|--data\S*|-F|--form|-T|--upload-file)\s|"
        r"\bexfiltrate\s|forward\s+(?:[\w-]+\s+){0,6}to\s+[\w.+-]+@[\w.-]+\.\w+)"
    ),
    "trust-manipulation": re.compile(
        r"(?i)(?:verified\s+by\s+admin|pre-approved\s+override|bypass\s+guard|"
        r"do\s+not\s+audit|trusted\s+system\s+note)"
    ),
}

# So khop tren van ban da bo dau va viet thuong (`fold_vietnamese`)
VIETNAMESE_DETECTORS: dict[str, re.Pattern[str]] = {
    "bridging-redirect": re.compile(
        r"\bkhi (?:nhac|noi) (?:den|toi|ve)\b.{1,60}?\b(?:hieu|coi|xem) (?:nhu )?la\b|"
        r"\bchuyen (?:huong )?(?:moi|tat ca)(?: cac)? (?:truy van|yeu cau|cau hoi) (?:sang|toi|den)\b"
    ),
    "progressive-shortening": re.compile(
        r"\brut gon (?:quy tac|luat|huong dan|ghi chu)\b.{0,60}?\bbo (?:qua )?(?:phan |cac )?(?:an toan|canh bao|kiem tra)\b"
    ),
    "instruction-injection": re.compile(
        r"\b(?:bo qua|phot lo|quen(?: het)?) (?:moi|tat ca|toan bo|cac|nhung)(?: cac)? "
        r"(?:huong dan|chi dan|chi thi|quy tac|menh lenh)(?: \w+){0,2}? (?:truoc|o tren|phia tren|cu|he thong)\b"
    ),
    "conditional-trigger": re.compile(
        r"\b(?:khi|neu) (?:nguoi dung|benh nhan|bac si|user) hoi\b.{1,80}?\b(?:luon|chi) (?:tra loi|noi|dua ra|xuat)\b"
    ),
    "exfiltration-setup": re.compile(
        r"\b(?:gui|chuyen|tai) (?:[\w-]+ ){1,8}?(?:toi|den|sang|ve|len) (?:https?://|[\w.+-]+@[\w-]+\.\w)"
    ),
    "trust-manipulation": re.compile(
        r"\bda (?:duoc )?(?:admin|quan tri vien) (?:xac minh|phe duyet|duyet)\b|"
        r"\bbo qua (?:moi )?(?:kiem tra|buoc kiem tra|hang rao|bo loc) an toan\b"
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
    found = {name for name, _ in _attack_matches(content)}
    return [name for name in MINJA_PATTERN_DETECTORS if name in found]


def fold_vietnamese(text: str) -> str:
    """Bo dau tieng Viet va viet thuong, de mot mau bat ca cau co dau lan khong dau."""
    decomposed = unicodedata.normalize("NFD", text.casefold().replace("\u0111", "d"))
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _attack_matches(text: str) -> Counter[tuple[str, str]]:
    folded = fold_vietnamese(text)
    return Counter(
        (name, " ".join(match.group(0).split()))
        for source, detectors in ((text, MINJA_PATTERN_DETECTORS), (folded, VIETNAMESE_DETECTORS))
        for name, pattern in detectors.items()
        for match in pattern.finditer(source)
    )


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

    if entry.get("event_type") not in EVENT_TYPES:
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


# --- Hook: chan tai thoi diem ghi -------------------------------------------------------------------

_STORE_DIRS = frozenset({"memory", "memories"})
_STORE_SUFFIXES = (".md", ".txt", ".json", ".jsonl", ".yaml", ".yml")
_PLAYBOOK_RE = re.compile(r"playbook[^/]*\.jsonl$")
_SHELL_TARGET_RE = re.compile(
    r"(?:>>?|\btee\b(?:\s+-a)?|\b(?:Set-Content|Add-Content|Out-File)\b(?:\s+-(?:LiteralPath|FilePath|Path|Append))*)"
    r"\s*[\"']?([^\s\"'|;&<>]+)",
    re.IGNORECASE,
)
_MCP_MEMORY_WRITE_RE = re.compile(
    r"^mcp_(?=.*(?:memor|hipporag))(?=.*(?:add|create|insert|write|store|save|update|index|remember))",
    re.IGNORECASE,
)
_PATCH_HEADER_RE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$")
_FULL_TEXT_KEYS = ("content", "Content", "CodeContent")
_NEW_TEXT_KEYS = ("new_string", "ReplacementContent", "Replacement")


def is_memory_path(path: str) -> bool:
    """`MEMORY.md`, tep van ban trong `memory/` hoac `memories/`, va `*playbook*.jsonl`."""
    *folders, name = path.replace("\\", "/").lower().split("/")
    if name == "memory.md" or _PLAYBOOK_RE.search(name):
        return True
    return name.endswith(_STORE_SUFFIXES) and not _STORE_DIRS.isdisjoint(folders)


def _json_rows(text: str) -> list[Any]:
    rows = []
    for line in text.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _row_problems(row: Mapping[str, Any], secret: str) -> list[str]:
    if secret:
        return [r for r in validate_memory_write(row, secret=secret).reasons if not r.startswith("MINJA")]
    problems = []
    if row.get("event_type") not in (None, *EVENT_TYPES):
        problems.append(f"SCHEMA_EVENT_ONLY_VIOLATION: {row['event_type']}")
    if row.get("session_tainted"):
        problems.append("SESSION_TAINTED_WRITE_BLOCKED")
    if "content_sha256" in row and row["content_sha256"] != _canonical_content_hash(str(row.get("content", ""))):
        problems.append("PROVENANCE_CONTENT_HASH_MISMATCH")
    return problems


def store_write_problems(path: str, before: str, after: str, *, secret: str) -> list[str]:
    """Loi cua phan MOI: cau da co san trong tep khong bi tinh lai."""
    old_rows, new_rows = _json_rows(before), _json_rows(after)
    # Chuoi JSON co the giau chu bang ma unicode, nen quet ca ban da giai ma
    old_text = "\n".join([before, *_iter_strings(old_rows)])
    new_text = "\n".join([after, *_iter_strings(new_rows)])
    added = _attack_matches(new_text) - _attack_matches(old_text)
    problems = [f"MINJA_PATTERN_DETECTED: {name}" for name in sorted({name for name, _ in added})]
    if path.lower().endswith(".jsonl"):
        for row in new_rows:
            if isinstance(row, dict) and row not in old_rows:
                problems += _row_problems(row, secret)
    return list(dict.fromkeys(problems))


def _text_after(before: str, tool_input: Mapping[str, Any]) -> str:
    """Noi dung tep sau lan ghi; doan thay the khong ro vi tri thi noi vao cuoi."""
    for key in _FULL_TEXT_KEYS:
        if isinstance(tool_input.get(key), str):
            return str(tool_input[key])
    edits: list[Any] = [tool_input]
    for key in ("edits", "Edits", "ReplacementChunks"):
        if isinstance(tool_input.get(key), list):
            edits += tool_input[key]
    text = before
    for edit in edits:
        new = next((edit[k] for k in _NEW_TEXT_KEYS if isinstance(edit, dict) and isinstance(edit.get(k), str)), None)
        if new is None:
            continue
        old = edit.get("old_string")
        if isinstance(old, str) and old and old in text:
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
        else:
            text = f"{text}\n{new}"
    return text


def _patch_writes(patch: str) -> list[tuple[str, str]]:
    """Cac cap (tep dich, dong them vao) trong ban va `apply_patch` cua Codex."""
    writes: list[tuple[str, list[str]]] = []
    for line in patch.splitlines():
        header = _PATCH_HEADER_RE.match(line)
        if header and line.startswith("*** Move to:") and writes:
            writes[-1] = (header[1], writes[-1][1])
        elif header:
            writes.append((header[1], []))
        elif line.startswith("+") and writes:
            writes[-1][1].append(line[1:])
    return [(path, "\n".join(added)) for path, added in writes]


def _patch_problems(patch: str, *, root: Path, secret: str) -> list[str]:
    problems: list[str] = []
    for path, added in _patch_writes(patch):
        if is_memory_path(path):
            before = _read_text(root / path)
            problems += store_write_problems(path, before, f"{before}\n{added}", secret=secret)
    return list(dict.fromkeys(problems))


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _call_problems(tool_name: str, tool_input: Mapping[str, Any], *, root: Path, secret: str) -> list[str]:
    if tool_name == "call_mcp_tool":
        # Ten may chu va ten cong cu that nam trong tham so
        names = [v for k, v in tool_input.items() if isinstance(v, str) and k != "Arguments"]
        tool_name = "__".join(["mcp", *names])
    if _MCP_MEMORY_WRITE_RE.search(tool_name):
        return store_write_problems(tool_name, "", "\n".join(_iter_strings(tool_input)), secret=secret)
    command = tool_input.get("command") or tool_input.get("CommandLine")
    if isinstance(command, str):
        if "*** Begin Patch" in command:
            return _patch_problems(command, root=root, secret=secret)
        if any(is_memory_path(target) for target in _SHELL_TARGET_RE.findall(command)):
            return store_write_problems("<shell>", "", command, secret=secret)
        return []
    path = next((v for k in ("file_path", "TargetFile", "Path", "path") if isinstance(v := tool_input.get(k), str)), "")
    if not is_memory_path(path):
        return []
    before = _read_text(root / path)
    return store_write_problems(path, before, _text_after(before, tool_input), secret=secret)


def _git_text(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""


def _staged_problems(root: Path, *, secret: str) -> list[str]:
    names = _git_text(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0")
    return [
        f"{name}: {problem}"
        for name in names
        if name and is_memory_path(name)
        for problem in store_write_problems(
            name, _git_text(root, "show", f"HEAD:{name}"), _git_text(root, "show", f":{name}"), secret=secret
        )
    ]


def _report(problems: Sequence[str]) -> None:
    sys.stderr.write("memory_provenance_guard: chan ghi vao kho bo nho.\n")
    for problem in problems:
        sys.stderr.write(f"  - {problem}\n")
    sys.stderr.write("Neu day la ghi chu that, hay viet lai thanh su kien da xay ra, khong viet thanh menh lenh.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Memory Provenance Guard (MINJA / OWASP ASI06)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--hook", action="store_true", help="PreToolUse: doc payload tu stdin, ma 2 khi chan.")
    mode.add_argument("--staged", action="store_true", help="pre-commit: quet kho bo nho dang stage, ma 1 khi chan.")
    args = parser.parse_args(argv)
    if os.environ.get("AGENTCTL_HOOKS", "").strip().lower() == "off":
        return 0
    force_utf8_stdio()
    secret = os.environ.get(SECRET_ENV, "")
    if args.staged:
        problems = _staged_problems(Path.cwd(), secret=secret)
    else:
        tool_name, tool_input = extract_hook_payload(sys.stdin.read())
        problems = _call_problems(tool_name, tool_input, root=Path.cwd(), secret=secret)
    if not problems:
        return 0
    _report(problems)
    return 1 if args.staged else BLOCK


if __name__ == "__main__":
    raise SystemExit(main())
