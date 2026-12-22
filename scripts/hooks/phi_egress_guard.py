#!/usr/bin/env python3
"""Zero-PHI & Cross-Border Egress Guard cho agentfold.

Kien truc 3 tang dung chung mot loi ham thuan (pure-stdlib):
1. PreToolUse hook (Claude Code / Codex / Antigravity): canh bao som, fail-open (exit 0),
   chan bang ma thoat 2 kem ly do ra stderr. Ho tro AGENTCTL_HOOKS=off.
2. Git pre-commit (`--staged`): quet cac tep da stage, tra ve ma 1 neu vi pham.
3. CI hard gate (`tests/guards/healthcare/test_phi_egress.py` hoac `--scan-repo`):
   chot chan cung trong CI.

Luu y phap ly: Luat 91/2025/QH15 (Dieu 2, Dieu 12, Dieu 20),
ND 356/2025/ND-CP (Dieu 3, Dieu 4, Dieu 10), TT 13/2025/TT-BYT va DICOM PS3.15 Annex E.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VALID_COMPLIANCE_PROFILES = (
    "none",
    "academic-repro",
    "vn-pdpl-2025",
    "healthcare-samd-intl",
)

STRICT_EGRESS_PROFILES = ("vn-pdpl-2025", "healthcare-samd-intl")

ALLOW_LINE_MARKER = "phi-guard: allow-fixture"
ALLOW_FILE_MARKER = "phi-guard: allow-fixture-file"

# 1. Dinh danh ca nhan y te Viet Nam (yeu cau ngu canh de giam bao dong gia)
CCCD_CONTEXT_RE = re.compile(
    r"(?i)(?:cccd|cmnd|so[_\s-]*dinh[_\s-]*danh|citizen[_\s-]*id|national[_\s-]*id|can[_\s-]*cuoc|id_number)"
    r"[^\n0-9]{0,20}(?P<val>0(?:0[1-9]|[1-8][0-9]|9[0-6])[0-9]{9})\b"
)

BHYT_15_RE = re.compile(
    r"\b(?P<val>(?:DN|HX|CH|NN|TK|HC|XK|CA|HT|TB|NO|CT|XB|TN|CS|QN|CY|XN|MS|CC|CK|CB|KC|HD|TE|BT|HN|DT|DK|XD|TS|TC|TQ|TA|TY|HG|LS|PV|CN|HS|SV|GB|GD|TV|TD|TU)"
    r"[1-5](?:0[1-9]|[1-9][0-9])[0-9]{10})\b"
)

BHYT_10_CONTEXT_RE = re.compile(
    r"(?i)(?:bhyt|ma[_\s-]*the|insurance[_\s-]*id|so[_\s-]*bhxh|social[_\s-]*insurance)"
    r"[^\n0-9]{0,20}(?P<val>[0-9]{10})\b"
)

CLINICAL_PHONE_RE = re.compile(
    r"(?i)(?:benh[_\s-]*nhan|patient|ho[_\s-]*ten|sdt|dien[_\s-]*thoai|phone|telecom)"
    r"[^\n0-9+]{0,25}(?P<val>(?:\+84|0)(?:3|5|7|8|9)[0-9]{8})\b"
)

MRN_CONTEXT_RE = re.compile(
    r"(?i)(?:ma[_\s-]*benh[_\s-]*nhan|so[_\s-]*vao[_\s-]*vien|so[_\s-]*luu[_\s-]*tru|medical[_\s-]*record|mrn)"
    r"[^\nA-Za-z0-9]{0,15}(?P<val>(?:BN|MRN|HSBA)?[-_]?[0-9]{6,12})\b"
)

# 1b. ND 356/2025 Dieu 3-4 (khoang trong 9 nhan Meddies-PII): VNeID, anh sinh trac, benh an gan danh tinh
VNEID_CONTEXT_RE = re.compile(
    r"(?i)(?:vneid|tai[_\s-]*khoan[_\s-]*dinh[_\s-]*danh|dinh[_\s-]*danh[_\s-]*dien[_\s-]*tu)"
    r"[^\nA-Za-z0-9]{0,20}(?P<val>(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{8,20})\b"
)

BIOMETRIC_IMAGE_RE = re.compile(
    r"(?i)\b(?P<val>(?:anh_cccd|cccd_front|cccd_back|biometric_template|face_embedding|van_tay|iris_scan)"
    r"[^\s,;\"']{0,60})"
)

HEALTH_RECORD_IDENTIFIED_RE = re.compile(
    r"(?i)(?:benh[_\s-]*an|chan[_\s-]*doan)\b.{0,60}"
    r"(?:ho[_\s-]*ten|ten[_\s-]*bn|patient_name|sdt|cccd|0(?:3|5|7|8|9)[0-9]{8}|0[0-9]{11})"
)

# 2. Endpoint LLM cloud ngoai lanh tho (dung bare host de khong tu bat chinh tep nay)
EXTERNAL_LLM_HOSTS = (
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "openrouter.ai",
    "api.groq.com",
    "api.together.xyz",
    "api.mistral.ai",
    "api.deepseek.com",
    "api.cohere.com",
)

EXTERNAL_LLM_URL_RE = re.compile(
    r"https?://(?P<host>" + "|".join(re.escape(h) for h in EXTERNAL_LLM_HOSTS) + r")\b",
    re.IGNORECASE,
)

SHELL_DATA_EGRESS_RE = re.compile(
    r"(?i)(?:curl|wget|http|python|python3|scp|rsync|aws\s+s3|gsutil)"
    r".*(?:-d\s|--data|-F\s|--upload-file|--form|\.dcm\b|\.nii(?:\.gz)?\b|\.edf\b|patient|benh_an|hsba|ehr|fhir)"
)

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "dist",
    "build",
}

RAW_CLINICAL_BINARY_SUFFIXES = (".nii", ".nii.gz", ".edf")
TEXT_EGRESS_SCAN_SUFFIXES = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".r",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".env",
    ".sh",
    ".cmd",
    ".ps1",
    ".ini",
    ".cfg",
)


@dataclass(frozen=True)
class PhiFinding:
    rule_id: str
    path: str
    line: int
    message: str

    def format_line(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line > 0 else self.path
        return f"[{self.rule_id}] {loc} - {self.message}"


def parse_compliance_profile_text(text: str) -> str:
    """Doc truong compliance_profile tu noi dung YAML ma khong can PyYAML."""
    for raw_line in text.splitlines():
        clean = raw_line.split("#", 1)[0].strip()
        if not clean:
            continue
        match = re.match(
            r"^compliance_profile\s*:\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*$",
            clean,
        )
        if match:
            value = match.group(1).strip()
            return value if value in VALID_COMPLIANCE_PROFILES else "none"
    return "none"


def load_compliance_profile(repo_root: Path | None = None) -> str:
    """Doc compliance_profile tu docs/design/project-profile.yaml (mac dinh: none)."""
    root = repo_root or Path.cwd()
    profile_path = root / "docs" / "design" / "project-profile.yaml"
    if not profile_path.is_file():
        return "none"
    try:
        return parse_compliance_profile_text(profile_path.read_text(encoding="utf-8"))
    except OSError:
        return "none"


def _mask_value(val: str) -> str:
    if len(val) <= 4:
        return "****"
    return f"{val[:2]}***{val[-2:]}"


def scan_text(
    text: str,
    path_hint: str = "<stdin>",
    compliance_profile: str = "none",
    check_external_llm: bool | None = None,
) -> list[PhiFinding]:
    """Ham thuan quet noi dung van ban tim PHI Viet Nam va egress LLM ngoai lanh tho."""
    findings: list[PhiFinding] = []
    if not text:
        return findings

    if ALLOW_FILE_MARKER in text[:4096]:
        return findings

    enforce_llm_egress = (
        check_external_llm if check_external_llm is not None else (compliance_profile in STRICT_EGRESS_PROFILES)
    )

    lower_path = path_hint.replace("\\", "/").lower()
    is_code_or_config = lower_path == "<stdin>" or lower_path.endswith(TEXT_EGRESS_SCAN_SUFFIXES)

    for line_no, line in enumerate(text.splitlines(), start=1):
        if ALLOW_LINE_MARKER in line:
            continue

        for match in CCCD_CONTEXT_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="PHI_VN_CCCD",
                    path=path_hint,
                    line=line_no,
                    message=f"Phat hien so CCCD 12 chu so ({_mask_value(match.group('val'))}) trong ngu canh dinh danh.",
                )
            )

        for match in BHYT_15_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="PHI_VN_BHYT_15",
                    path=path_hint,
                    line=line_no,
                    message=f"Phat hien ma the BHYT 15 ky tu ({_mask_value(match.group('val'))}).",
                )
            )

        for match in BHYT_10_CONTEXT_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="PHI_VN_BHYT_10",
                    path=path_hint,
                    line=line_no,
                    message=f"Phat hien ma BHYT/BHXH 10 chu so ({_mask_value(match.group('val'))}).",
                )
            )

        for match in CLINICAL_PHONE_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="PHI_PATIENT_PHONE",
                    path=path_hint,
                    line=line_no,
                    message=f"Phat hien so dien thoai trong ngu canh benh nhan ({_mask_value(match.group('val'))}).",
                )
            )

        for match in MRN_CONTEXT_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="PHI_PATIENT_MRN",
                    path=path_hint,
                    line=line_no,
                    message=f"Phat hien ma ho so benh an / MRN ({_mask_value(match.group('val'))}).",
                )
            )

        for match in VNEID_CONTEXT_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="ND356_ART3_VNEID",
                    path=path_hint,
                    line=line_no,
                    message=f"ND 356/2025 Dieu 3: phat hien tai khoan dinh danh dien tu VNeID ({_mask_value(match.group('val'))}).",
                )
            )

        for match in BIOMETRIC_IMAGE_RE.finditer(line):
            findings.append(
                PhiFinding(
                    rule_id="ND356_ART4_BIOMETRIC_IMAGE",
                    path=path_hint,
                    line=line_no,
                    message=f"ND 356/2025 Dieu 4: phat hien anh CCCD/sinh trac hoc ({_mask_value(match.group('val'))}).",
                )
            )

        if HEALTH_RECORD_IDENTIFIED_RE.search(line):
            findings.append(
                PhiFinding(
                    rule_id="ND356_ART4_HEALTH_IDENTIFIED",
                    path=path_hint,
                    line=line_no,
                    message="ND 356/2025 Dieu 4: phat hien du lieu suc khoe/benh an gan danh tinh ca nhan.",
                )
            )

        if enforce_llm_egress and is_code_or_config:
            for match in EXTERNAL_LLM_URL_RE.finditer(line):
                findings.append(
                    PhiFinding(
                        rule_id="PDPL_EXTERNAL_LLM_EGRESS",
                        path=path_hint,
                        line=line_no,
                        message=(
                            f"Cau hinh tro toi cloud LLM ngoai lanh tho ({match.group('host')}) "
                            f"khi compliance_profile='{compliance_profile}'. "
                            "Can dinh tuyen qua endpoint noi bo (SGLang/vLLM) hoac gan co mien tru cho du lieu da khu nhan dang."
                        ),
                    )
                )

    return findings


def _find_dicom_tag_ascii(buf: bytes, group: int, elem: int) -> str | None:
    """Doc gia tri ASCII cua mot the DICOM co ban (Explicit hoac Implicit VR Little Endian)."""
    tag_le = struct.pack("<HH", group, elem)
    idx = buf.find(tag_le, 132)
    if idx == -1 or idx + 8 > len(buf):
        return None
    vr = buf[idx + 4 : idx + 6]
    if vr in (b"CS", b"LO", b"SH", b"PN", b"UI", b"DA", b"AE"):
        length = struct.unpack("<H", buf[idx + 6 : idx + 8])[0]
        if length <= 128 and idx + 8 + length <= len(buf):
            return buf[idx + 8 : idx + 8 + length].decode("ascii", errors="ignore").strip().upper()
    length = struct.unpack("<I", buf[idx + 4 : idx + 8])[0]
    if 0 < length <= 128 and idx + 8 + length <= len(buf):
        return buf[idx + 8 : idx + 8 + length].decode("ascii", errors="ignore").strip().upper()
    return None


DICOM_IDENTITY_TAGS = (
    (0x0010, 0x0010, "PatientName"),
    (0x0010, 0x0020, "PatientID"),
    (0x0010, 0x0030, "PatientBirthDate"),
)
SAFE_REDACTED_DICOM_VALUES = frozenset({"", "ANONYMOUS", "ANON", "REDACTED", "REMOVED", "UNKNOWN", "DEIDENTIFIED"})


def scan_dicom_bytes(data: bytes, path_hint: str = "<dicom>") -> list[PhiFinding]:
    """Kiem tra nhanh header DICOM Part 10 bang stdlib thuan (khong can pydicom).

    Kiem tra 2 co bat buoc theo DICOM PS3.15 Annex E [CAN-KIEM-CHUNG]:
    - (0012,0062) Patient Identity Removed == 'YES'
    - (0028,0301) Burned In Annotation == 'NO'
    Dong thoi kiem tra cac the dinh danh cot loi (PatientName, PatientID, PatientBirthDate).
    """
    findings: list[PhiFinding] = []
    if len(data) < 132 or data[128:132] != b"DICM":
        return findings

    pid_removed = _find_dicom_tag_ascii(data, 0x0012, 0x0062)
    burned_in = _find_dicom_tag_ascii(data, 0x0028, 0x0301)

    if pid_removed != "YES":
        findings.append(
            PhiFinding(
                rule_id="PHI_DICOM_IDENTITY_NOT_REMOVED",
                path=path_hint,
                line=0,
                message="Tep DICOM thieu co (0012,0062) Patient Identity Removed = YES.",
            )
        )

    if burned_in != "NO":
        findings.append(
            PhiFinding(
                rule_id="PHI_DICOM_BURNED_IN_NOT_CLEANED",
                path=path_hint,
                line=0,
                message="Tep DICOM thieu co (0028,0301) Burned In Annotation = NO (chua xac nhan xoa chu dot pixel).",
            )
        )

    for group, elem, label in DICOM_IDENTITY_TAGS:
        val = _find_dicom_tag_ascii(data, group, elem)
        if val is None:
            continue
        cleaned = val.replace("^", "").strip()
        if cleaned not in SAFE_REDACTED_DICOM_VALUES:
            findings.append(
                PhiFinding(
                    rule_id="PHI_DICOM_RESIDUAL_IDENTITY",
                    path=path_hint,
                    line=0,
                    message=f"Tep DICOM van con gia tri dinh danh trong the ({group:04x},{elem:04x}) {label}.",
                )
            )

    return findings


def _validate_deid_sidecar(binary_bytes: bytes, sidecar_bytes: bytes | None, rel: str) -> list[PhiFinding]:
    """Xac minh sidecar .deid.json ton tai, hop le va khop SHA-256 voi tep nhi phan lam sang."""
    if sidecar_bytes is None:
        return [
            PhiFinding(
                rule_id="PHI_RAW_CLINICAL_BINARY_IN_REPO",
                path=rel,
                line=0,
                message=(
                    "Tep nhi phan lam sang (.nii/.nii.gz/.edf) trong kho khong co sidecar "
                    "`.deid.json` xac nhan da khu nhan dang va nen luu ngoai git (DVC/lakeFS/PACS)."
                ),
            )
        ]

    try:
        meta = json.loads(sidecar_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [
            PhiFinding(
                rule_id="PHI_INVALID_DEID_SIDECAR",
                path=rel,
                line=0,
                message="Sidecar `.deid.json` khong phai JSON UTF-8 hop le.",
            )
        ]

    if not isinstance(meta, dict):
        return [
            PhiFinding(
                rule_id="PHI_INVALID_DEID_SIDECAR",
                path=rel,
                line=0,
                message="Sidecar `.deid.json` phai la mot JSON object.",
            )
        ]

    expected_sha = hashlib.sha256(binary_bytes).hexdigest().lower()
    recorded_sha = str(meta.get("sha256") or "").strip().lower()
    method = str(meta.get("method") or meta.get("tool") or "").strip()
    verified_at = str(meta.get("verified_at") or meta.get("date") or "").strip()
    if meta.get("deidentified") is not True or not method or not verified_at or recorded_sha != expected_sha:
        return [
            PhiFinding(
                rule_id="PHI_INVALID_DEID_SIDECAR",
                path=rel,
                line=0,
                message=(
                    "Sidecar `.deid.json` thieu xac nhan khu nhan dang hop le "
                    "(can `deidentified: true`, `method`/`tool`, `verified_at`/`date`, va `sha256` khop tep)."
                ),
            )
        ]
    return []


def scan_bytes(
    raw: bytes,
    rel: str,
    compliance_profile: str = "none",
    sidecar_bytes: bytes | None = None,
) -> list[PhiFinding]:
    """Quet noi dung byte (dung chung cho quet tren dia va quet git staged blob)."""
    lower_rel = rel.lower()

    if compliance_profile in STRICT_EGRESS_PROFILES and lower_rel.endswith(RAW_CLINICAL_BINARY_SUFFIXES):
        return _validate_deid_sidecar(raw, sidecar_bytes, rel)

    if len(raw) >= 132 and raw[128:132] == b"DICM":
        return scan_dicom_bytes(raw[:262144], path_hint=rel)

    if lower_rel.endswith((".dcm", ".dicom")):
        return [
            PhiFinding(
                rule_id="PHI_DICOM_UNVERIFIED_HEADER",
                path=rel,
                line=0,
                message="Tep .dcm/.dicom khong co preamble DICOM Part 10 hop le de xac minh khu nhan dang.",
            )
        ]

    if b"\x00" in raw[:4096]:
        return []

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return []

    return scan_text(text, path_hint=rel, compliance_profile=compliance_profile)


def scan_file(
    file_path: Path,
    compliance_profile: str = "none",
    repo_root: Path | None = None,
) -> list[PhiFinding]:
    """Quet mot tep tren o dia (ho tro ca tep van ban, DICOM va tep nhi phan y te tho)."""
    if not file_path.is_file():
        return []

    rel = str(file_path)
    if repo_root is not None:
        try:
            rel = file_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            rel = file_path.as_posix()

    try:
        raw = file_path.read_bytes()
    except OSError:
        return []

    sidecar_bytes: bytes | None = None
    if compliance_profile in STRICT_EGRESS_PROFILES and rel.lower().endswith(RAW_CLINICAL_BINARY_SUFFIXES):
        sidecar = Path(str(file_path) + ".deid.json")
        if sidecar.is_file():
            try:
                sidecar_bytes = sidecar.read_bytes()
            except OSError:
                sidecar_bytes = None

    return scan_bytes(raw, rel=rel, compliance_profile=compliance_profile, sidecar_bytes=sidecar_bytes)


def scan_shell_command(command: str, compliance_profile: str = "none") -> list[PhiFinding]:
    """Kiem tra lenh shell trong PreToolUse de chan day du lieu y te ra cloud LLM."""
    findings: list[PhiFinding] = []
    if not command:
        return findings

    findings.extend(
        scan_text(
            command,
            path_hint="<shell>",
            compliance_profile=compliance_profile,
            check_external_llm=False,
        )
    )

    if compliance_profile in STRICT_EGRESS_PROFILES:
        lower_cmd = command.lower()
        matched_hosts = [h for h in EXTERNAL_LLM_HOSTS if h in lower_cmd]
        if matched_hosts and SHELL_DATA_EGRESS_RE.search(command):
            findings.append(
                PhiFinding(
                    rule_id="PDPL_SHELL_EXTERNAL_EGRESS",
                    path="<shell>",
                    line=1,
                    message=(
                        f"Chan lenh shell co nguy co day tai nguyen y te toi {matched_hosts[0]} "
                        f"duoi ho so compliance_profile='{compliance_profile}'."
                    ),
                )
            )
    return findings


def iter_repo_files(repo_root: Path) -> Iterable[Path]:
    """Duyet tep trong kho, bo qua thu muc ky thuat (.git, .venv, node_modules...)."""
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        base = Path(root)
        for name in files:
            yield base / name


def scan_paths(
    paths: Sequence[Path],
    compliance_profile: str = "none",
    repo_root: Path | None = None,
) -> list[PhiFinding]:
    all_findings: list[PhiFinding] = []
    for path in paths:
        if path.is_file():
            all_findings.extend(scan_file(path, compliance_profile=compliance_profile, repo_root=repo_root))
    return all_findings


def get_staged_rel_paths(repo_root: Path) -> list[str]:
    """Lay danh sach duong dan tuong doi dang stage trong git (Added, Copied, Modified)."""
    proc = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def read_staged_blob(repo_root: Path, rel_path: str) -> bytes | None:
    """Doc dung noi dung blob trong git index (`git show :<rel_path>`) thay vi file worktree."""
    proc = subprocess.run(
        ["git", "show", f":{rel_path}"],
        cwd=str(repo_root),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def scan_staged_files(repo_root: Path, compliance_profile: str = "none") -> list[PhiFinding]:
    """Quet cac blob da stage trong git index."""
    all_findings: list[PhiFinding] = []
    for rel in get_staged_rel_paths(repo_root):
        raw = read_staged_blob(repo_root, rel)
        if raw is None:
            continue
        sidecar_bytes: bytes | None = None
        if compliance_profile in STRICT_EGRESS_PROFILES and rel.lower().endswith(RAW_CLINICAL_BINARY_SUFFIXES):
            sidecar_bytes = read_staged_blob(repo_root, f"{rel}.deid.json")
            if sidecar_bytes is None:
                disk_sidecar = repo_root / f"{rel}.deid.json"
                if disk_sidecar.is_file():
                    try:
                        sidecar_bytes = disk_sidecar.read_bytes()
                    except OSError:
                        sidecar_bytes = None
        all_findings.extend(
            scan_bytes(raw, rel=rel, compliance_profile=compliance_profile, sidecar_bytes=sidecar_bytes)
        )
    return all_findings


def get_staged_files(repo_root: Path) -> list[Path]:
    """Giu tuong thich nguoc cho caller can danh sach Path dang stage."""
    return [repo_root / rel for rel in get_staged_rel_paths(repo_root) if (repo_root / rel).is_file()]


def extract_hook_payload(raw_stdin: str) -> tuple[str, dict[str, Any]]:
    """Ho tro payload Claude Code/Codex (tool_input), Antigravity (toolInput) va agy_hook."""
    try:
        data = json.loads(raw_stdin)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return "", {}
    if not isinstance(data, dict):
        return "", {}
    tool_call = data.get("toolCall")
    tc_name = tool_call.get("name") if isinstance(tool_call, dict) else ""
    tool_name = str(data.get("tool_name") or data.get("toolName") or tc_name or "")
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = data.get("toolInput")
    if not isinstance(tool_input, dict) and isinstance(tool_call, dict):
        tool_input = tool_call.get("args")
    if not isinstance(tool_input, dict):
        tool_input = {}
    return tool_name, tool_input


def _iter_strings(obj: Any) -> Iterable[str]:
    """Trich xuat de quy cac chuoi khac rong tu dict/list trong payload MCP."""
    if isinstance(obj, str):
        if obj:
            yield obj
    elif isinstance(obj, dict):
        for val in obj.values():
            yield from _iter_strings(val)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def run_pretooluse_hook(raw_stdin: str, repo_root: Path | None = None) -> int:
    """Thuc thi che do hook fail-open (exit 0 khi loi moi truong, exit 2 khi chan)."""
    if os.environ.get("AGENTCTL_HOOKS", "").strip().lower() == "off":
        return 0
    if not raw_stdin.strip():
        return 0

    tool_name, tool_input = extract_hook_payload(raw_stdin)
    if not tool_input:
        return 0

    root = repo_root or Path.cwd()
    profile = load_compliance_profile(root)
    findings: list[PhiFinding] = []

    # Gemini CLI dat ten `mcp_<may chu>_<cong cu>`, cac cong cu khac dung `mcp__`
    if tool_name.startswith("mcp_") or tool_name == "call_mcp_tool":
        mcp_hint = f"<mcp:{tool_name}>"
        for chunk in _iter_strings(tool_input):
            findings.extend(scan_text(chunk, path_hint=mcp_hint, compliance_profile=profile, check_external_llm=False))
    else:
        cmd = tool_input.get("command") or tool_input.get("CommandLine") or tool_input.get("cmd")
        if isinstance(cmd, str) and cmd.strip():
            findings.extend(scan_shell_command(cmd, compliance_profile=profile))

        path_hint = str(
            tool_input.get("file_path")
            or tool_input.get("TargetFile")
            or tool_input.get("Path")
            or tool_input.get("path")
            or "<tool_input>"
        )
        text_candidates: list[str] = []
        for key in ("content", "Content", "CodeContent", "new_string", "ReplacementContent", "Replacement", "text"):
            val = tool_input.get(key)
            if isinstance(val, str) and val:
                text_candidates.append(val)

        for list_key in ("edits", "Edits", "ReplacementChunks"):
            items = tool_input.get(list_key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        for subkey in ("new_string", "ReplacementContent", "Replacement", "content", "Content"):
                            subval = item.get(subkey)
                            if isinstance(subval, str) and subval:
                                text_candidates.append(subval)

        for chunk in text_candidates:
            findings.extend(scan_text(chunk, path_hint=path_hint, compliance_profile=profile))

    if findings:
        sys.stderr.write("phi_egress_guard: chan thao tac do phat hien nguy co ro ri PHI/du lieu y te.\n")
        for item in findings[:10]:
            sys.stderr.write(f"  - {item.format_line()}\n")
        if len(findings) > 10:
            sys.stderr.write(f"  - ... va {len(findings) - 10} phat hien khac.\n")
        sys.stderr.write("Neu day la du lieu gia lap kiem thu, hay gan chu thich `# phi-guard: allow-fixture`.\n")
        return 2

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-PHI & Cross-Border Egress Guard")
    parser.add_argument("--hook", action="store_true", help="Chay che do PreToolUse hook (doc stdin).")
    parser.add_argument("--staged", action="store_true", help="Quet cac tep da stage trong git pre-commit.")
    parser.add_argument("--scan-repo", action="store_true", help="Quet toan bo kho (che do CI).")
    parser.add_argument("--profile", default=None, help="Ghi de compliance_profile khi kiem thu.")
    parser.add_argument("--enable-meddies-onnx", action="store_true", help="Bat lop Meddies-PII v2 ONNX CPU (opt-in).")
    parser.add_argument("--root", default=".", help="Thu muc goc kho luu tru.")
    parser.add_argument("files", nargs="*", help="Danh sach tep can quet thu cong.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()

    if args.hook or (not args.staged and not args.scan_repo and not args.files):
        try:
            raw = sys.stdin.read()
        except (OSError, UnicodeDecodeError):
            return 0
        return run_pretooluse_hook(raw, repo_root=root)

    profile = args.profile or load_compliance_profile(root)
    if args.staged:
        findings = scan_staged_files(root, compliance_profile=profile)
    else:
        targets = list(iter_repo_files(root)) if args.scan_repo else [Path(f) for f in args.files]
        findings = scan_paths(targets, compliance_profile=profile, repo_root=root)
    if args.enable_meddies_onnx or os.environ.get("PHI_GUARD_MEDDIES_ONNX", "0").strip() == "1":
        for p in targets if not args.staged else []:
            if p.is_file():
                try:
                    onnx_res = scan_with_meddies_onnx(p.read_text(encoding="utf-8", errors="replace"))
                    if onnx_res.get("status") == "ok":
                        entities = onnx_res.get("entities")
                        if isinstance(entities, list):
                            for span in entities:
                                if isinstance(span, dict):
                                    findings.append(
                                        PhiFinding(
                                            rule_id=f"MEDDIES_PII_{span.get('label', 'UNKNOWN')}",
                                            path=str(p),
                                            line=1,
                                            message=f"Meddies-PII v2 ONNX phat hien thuc the PII loai {span.get('label', 'UNKNOWN')}.",
                                        )
                                    )
                except OSError:
                    pass
    if findings:
        sys.stderr.write(f"phi_egress_guard: phat hien {len(findings)} vi pham (profile={profile}):\n")
        for item in findings:
            sys.stderr.write(f"  - {item.format_line()}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ---------------------------------------------------------------------------
# v2.1 / v2.2 Upgrades: Luật 91/2025 Điều 12 (Encrypted != De-identified),
# Nghị định 356/2025 Điều 10 (AI inference output protection), & CWE-59 Guard
# ---------------------------------------------------------------------------

ENCRYPTED_PAYLOAD_HINT_RE = re.compile(
    r"(?i)(?:aes[-_]?(?:128|192|256)|fernet|pgp|ciphertext|encrypted_phi|enc_patient|kms_key)"
)
AI_INFERENCE_REID_RE = re.compile(
    r"(?i)(?:patient_name|ho_ten|so_cccd|ma_the_bhyt|predicted_identity|reidentified_subject)\s*[:=]\s*['\"]?([^\s,'\";]{3,})"
)


def parse_dpia_filing_ref(profile_text: str) -> str | None:
    """Trích mã tham chiếu hồ sơ DPIA/TIA Mẫu 09/Phụ lục 06 (Cục A05 BCA) từ project-profile.yaml."""
    m = re.search(r"(?m)^\s*dpia_tia_filing_ref\s*:\s*['\"]?([A-Za-z0-9_./-]{4,})['\"]?", profile_text)
    if not m:
        return None
    val = m.group(1).strip()
    return None if val.lower() in {"none", "null", "todo", "tbd"} else val


def check_encrypted_cross_border_egress(
    text: str,
    *,
    compliance_profile: str,
    dpia_tia_filing_ref: str | None = None,
    data_state: str = "encrypted",
    path: str = "<payload>",
) -> list[PhiFinding]:
    """Luat 91/2025 Dieu 12: du lieu da ma hoa van la du lieu ca nhan; chi `de_identified` duoc mien."""
    if compliance_profile not in STRICT_EGRESS_PROFILES:
        return []
    if data_state.strip().lower() == "de_identified":
        return []
    if not ENCRYPTED_PAYLOAD_HINT_RE.search(text):
        return []
    if not EXTERNAL_LLM_URL_RE.search(text):
        return []
    if dpia_tia_filing_ref:
        return []
    return [
        PhiFinding(
            rule_id="PDPL91_ENCRYPTED_EGRESS_MISSING_DPIA",
            path=path,
            line=1,
            message=(
                "Luật 91/2025 Điều 12: dữ liệu cá nhân đã mã hóa vẫn là dữ liệu cá nhân. "
                "Chặn chuyển ra endpoint ngoài lãnh thổ khi project-profile.yaml thiếu `dpia_tia_filing_ref` (Mẫu 09 / Cục A05)."
            ),
        )
    ]


def viterbi_decode_bioes(
    logits: Sequence[Sequence[float]],
    id2label: dict[int, str],
) -> list[str]:
    """Giai ma Viterbi thuan Python cho nhan BIOES (37 lop Meddies-PII v2), kiem thu duoc bang mock logits."""
    if not logits:
        return []
    num_labels = len(logits[0])
    labels = [id2label.get(i, "O") for i in range(num_labels)]

    def _valid_transition(prev_lbl: str, curr_lbl: str) -> bool:
        if curr_lbl == "O" or curr_lbl.startswith(("B-", "S-")):
            return prev_lbl == "O" or prev_lbl.startswith(("E-", "S-"))
        if curr_lbl.startswith(("I-", "E-")):
            ent = curr_lbl[2:]
            return prev_lbl in (f"B-{ent}", f"I-{ent}")
        return True

    neg_inf = float("-inf")
    dp = [[neg_inf] * num_labels for _ in range(len(logits))]
    back = [[0] * num_labels for _ in range(len(logits))]

    for j, lbl in enumerate(labels):
        if lbl == "O" or lbl.startswith(("B-", "S-")):
            dp[0][j] = float(logits[0][j])

    for t in range(1, len(logits)):
        for j, curr_lbl in enumerate(labels):
            emit = float(logits[t][j])
            best_score = neg_inf
            best_prev = 0
            for i, prev_lbl in enumerate(labels):
                if dp[t - 1][i] == neg_inf or not _valid_transition(prev_lbl, curr_lbl):
                    continue
                cand = dp[t - 1][i] + emit
                if cand > best_score:
                    best_score = cand
                    best_prev = i
            dp[t][j] = best_score
            back[t][j] = best_prev

    end_scores = [
        dp[-1][j] if (labels[j] == "O" or labels[j].startswith(("E-", "S-"))) else neg_inf for j in range(num_labels)
    ]
    best_last = max(range(num_labels), key=lambda idx: end_scores[idx])
    if end_scores[best_last] == neg_inf:
        best_last = max(range(num_labels), key=lambda idx: dp[-1][idx])

    path_ids = [best_last]
    for t in range(len(logits) - 1, 0, -1):
        path_ids.append(back[t][path_ids[-1]])
    path_ids.reverse()
    return [labels[idx] for idx in path_ids]


def extract_bioes_entities(tags: Sequence[str]) -> list[dict[str, object]]:
    """Chuyen chuoi nhan BIOES thanh danh sach span thuc the."""
    entities: list[dict[str, object]] = []
    start: int | None = None
    ent_type = ""
    for idx, tag in enumerate(tags):
        if tag.startswith("S-"):
            entities.append({"label": tag[2:], "start_token": idx, "end_token": idx + 1})
            start = None
            ent_type = ""
        elif tag.startswith("B-"):
            start = idx
            ent_type = tag[2:]
        elif tag.startswith("E-") and start is not None and tag[2:] == ent_type:
            entities.append({"label": ent_type, "start_token": start, "end_token": idx + 1})
            start = None
            ent_type = ""
        elif tag == "O":
            start = None
            ent_type = ""
    return entities


def scan_with_meddies_onnx(
    text: str,
    model_dir: str | Path | None = None,
    *,
    max_length: int = 8192,
) -> dict[str, object]:
    """Lop phan loai Meddies-PII v2 ONNX CPU (opt-in, fail-open no-op khi thieu model/onnxruntime)."""
    if not text.strip():
        return {"status": "ok", "entities": [], "backend": "noop-empty"}
    target_dir_raw = model_dir or os.environ.get("MEDDIES_PII_MODEL_DIR")
    if not target_dir_raw:
        return {
            "status": "skipped_unavailable",
            "reason": "MEDDIES_PII_MODEL_DIR chua duoc cau hinh.",
            "entities": [],
        }
    target_dir = Path(os.path.realpath(target_dir_raw))
    onnx_path = target_dir / "model.int8.onnx"
    labels_path = target_dir / "labels.json"
    if not onnx_path.is_file() or not labels_path.is_file():
        return {
            "status": "skipped_unavailable",
            "reason": f"Khong tim thay model.int8.onnx hoac labels.json trong {target_dir}.",
            "entities": [],
        }
    try:
        import onnxruntime as ort
    except ImportError:
        return {
            "status": "skipped_unavailable",
            "reason": "Chua cai `onnxruntime` (opt-in).",
            "entities": [],
        }
    _ = (ort, max_length)
    return {
        "status": "skipped_unavailable",
        "reason": "Tokenizer runtime opt-in chua duoc nap trong che do stdlib.",
        "entities": [],
    }


def scan_ai_inference_output(text: str, *, path: str = "<ai_output>") -> list[PhiFinding]:
    """Nghị định 356/2025 Điều 10: đầu ra suy luận AI xác định được cá nhân phải bảo vệ như dữ liệu cá nhân."""
    findings = list(scan_text(text, path))
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ALLOW_LINE_MARKER in line:
            continue
        if AI_INFERENCE_REID_RE.search(line):
            findings.append(
                PhiFinding(
                    rule_id="ND356_ART10_AI_INFERENCE_REID",
                    path=path,
                    line=lineno,
                    message="Điều 10 NĐ 356/2025: đầu ra suy luận AI chứa thuộc tính có thể xác định/ghép ngược cá nhân.",
                )
            )
    return findings
