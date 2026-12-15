"""Chot chan cung CI cho Zero-PHI Egress va an toan DICOM metadata."""

from __future__ import annotations

import struct
from pathlib import Path

from scripts.hooks.phi_egress_guard import (
    iter_repo_files,
    load_compliance_profile,
    parse_compliance_profile_text,
    scan_dicom_bytes,
    scan_paths,
    scan_shell_command,
    scan_text,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_dicom(pid_removed: str | None = None, burned_in: str | None = None) -> bytes:
    buf = bytearray(b"\x00" * 128 + b"DICM")

    def add_cs(group: int, elem: int, val: str) -> None:
        raw = val.encode("ascii")
        if len(raw) % 2 == 1:
            raw += b" "
        buf.extend(struct.pack("<HH2sH", group, elem, b"CS", len(raw)))
        buf.extend(raw)

    if pid_removed is not None:
        add_cs(0x0012, 0x0062, pid_removed)
    if burned_in is not None:
        add_cs(0x0028, 0x0301, burned_in)
    return bytes(buf)


def test_parse_compliance_profile_defaults_to_none() -> None:
    assert parse_compliance_profile_text("version: 1\nproject_type: web-api\npacks: []\n") == "none"
    assert parse_compliance_profile_text("compliance_profile: vn-pdpl-2025 # note\n") == "vn-pdpl-2025"
    assert parse_compliance_profile_text("compliance_profile: invalid-val\n") == "none"


def test_detects_vn_phi_patterns_without_false_positives() -> None:
    fake_cccd = "001095" + "012345"
    fake_bhyt15 = "DN401" + "2345678901"
    fake_bhyt10 = "01234" + "56789"
    fake_phone = "0912" + "345678"
    fake_mrn = "BN-2026" + "0012"

    assert any(f.rule_id == "PHI_VN_CCCD" for f in scan_text(f"cccd: {fake_cccd}"))
    assert scan_text(f"timestamp: 170000{fake_cccd[-6:]}") == []
    assert any(f.rule_id == "PHI_VN_BHYT_15" for f in scan_text(f"ma_the = {fake_bhyt15}"))
    assert any(f.rule_id == "PHI_VN_BHYT_10" for f in scan_text(f"so_bhxh: {fake_bhyt10}"))
    assert any(f.rule_id == "PHI_PATIENT_PHONE" for f in scan_text(f"patient_phone: {fake_phone}"))
    assert scan_text(f"listen_port: {fake_phone}") == []
    assert any(f.rule_id == "PHI_PATIENT_MRN" for f in scan_text(f"ma_benh_nhan: {fake_mrn}"))


def test_fixture_allow_marker_exempts_synthetic_data() -> None:
    fake_cccd = "001095" + "012345"
    line = f"cccd: {fake_cccd}  # phi-guard: allow-fixture"
    assert scan_text(line) == []


def test_external_llm_egress_blocked_only_under_strict_profiles() -> None:
    sample_url = "BASE_URL = 'https://" + "api.openai.com" + "/v1'"
    assert scan_text(sample_url, path_hint="src/llm/gateway.py", compliance_profile="none") == []
    findings = scan_text(sample_url, path_hint="src/llm/gateway.py", compliance_profile="vn-pdpl-2025")
    assert any(f.rule_id == "PDPL_EXTERNAL_LLM_EGRESS" for f in findings)
    local_url = "BASE_URL = 'http://localhost:8000/v1'"
    assert scan_text(local_url, path_hint="src/llm/gateway.py", compliance_profile="vn-pdpl-2025") == []


def test_shell_egress_guard() -> None:
    cmd = "curl -d @patient.json https://" + "api.openai.com" + "/v1/responses"
    assert scan_shell_command(cmd, compliance_profile="none") == []
    assert any(
        f.rule_id == "PDPL_SHELL_EXTERNAL_EGRESS" for f in scan_shell_command(cmd, compliance_profile="vn-pdpl-2025")
    )
    local_cmd = "curl -d @patient.json http://127.0.0.1:8000/v1/responses"
    assert scan_shell_command(local_cmd, compliance_profile="vn-pdpl-2025") == []


def test_dicom_header_deid_flags() -> None:
    assert scan_dicom_bytes(_make_dicom("YES", "NO")) == []
    missing_pid = scan_dicom_bytes(_make_dicom(None, "NO"))
    assert any(f.rule_id == "PHI_DICOM_IDENTITY_NOT_REMOVED" for f in missing_pid)
    dirty_pixel = scan_dicom_bytes(_make_dicom("YES", "YES"))
    assert any(f.rule_id == "PHI_DICOM_BURNED_IN_NOT_CLEANED" for f in dirty_pixel)


def test_repository_has_no_phi_violations() -> None:
    profile = load_compliance_profile(REPO_ROOT)
    findings = scan_paths(list(iter_repo_files(REPO_ROOT)), compliance_profile=profile, repo_root=REPO_ROOT)
    assert findings == [], "\n".join(f.format_line() for f in findings)
