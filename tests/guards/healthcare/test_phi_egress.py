"""Chot chan cung CI cho Zero-PHI Egress va an toan DICOM metadata."""

from __future__ import annotations

import hashlib
import json
import struct
import subprocess
from pathlib import Path

from scripts.hooks.phi_egress_guard import (
    iter_repo_files,
    load_compliance_profile,
    parse_compliance_profile_text,
    run_pretooluse_hook,
    scan_dicom_bytes,
    scan_file,
    scan_paths,
    scan_shell_command,
    scan_staged_files,
    scan_text,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_dicom(
    pid_removed: str | None = None,
    burned_in: str | None = None,
    patient_name: str | None = None,
    patient_id: str | None = None,
) -> bytes:
    buf = bytearray(b"\x00" * 128 + b"DICM")

    def add_tag(group: int, elem: int, vr: bytes, val: str) -> None:
        raw = val.encode("ascii")
        if len(raw) % 2 == 1:
            raw += b" "
        buf.extend(struct.pack("<HH2sH", group, elem, vr, len(raw)))
        buf.extend(raw)

    if pid_removed is not None:
        add_tag(0x0012, 0x0062, b"CS", pid_removed)
    if burned_in is not None:
        add_tag(0x0028, 0x0301, b"CS", burned_in)
    if patient_name is not None:
        add_tag(0x0010, 0x0010, b"PN", patient_name)
    if patient_id is not None:
        add_tag(0x0010, 0x0020, b"LO", patient_id)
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
    assert scan_dicom_bytes(_make_dicom("YES", "NO", patient_name="ANONYMOUS", patient_id="")) == []
    missing_pid = scan_dicom_bytes(_make_dicom(None, "NO"))
    assert any(f.rule_id == "PHI_DICOM_IDENTITY_NOT_REMOVED" for f in missing_pid)
    dirty_pixel = scan_dicom_bytes(_make_dicom("YES", "YES"))
    assert any(f.rule_id == "PHI_DICOM_BURNED_IN_NOT_CLEANED" for f in dirty_pixel)
    residual = scan_dicom_bytes(_make_dicom("YES", "NO", patient_name="NGUYEN^VAN^A"))
    assert any(f.rule_id == "PHI_DICOM_RESIDUAL_IDENTITY" for f in residual)


def test_mcp_outbound_phi_hook_and_matchers(tmp_path: Path) -> None:
    (tmp_path / "docs" / "design").mkdir(parents=True)
    (tmp_path / "docs" / "design" / "project-profile.yaml").write_text(
        "version: 1\ncompliance_profile: vn-pdpl-2025\n", encoding="utf-8"
    )
    fake_cccd = "001095" + "012345"
    blocked_payload = json.dumps({"tool_name": "mcp__pubmed-mcp__search", "tool_input": {"query": f"cccd {fake_cccd}"}})
    assert run_pretooluse_hook(blocked_payload, repo_root=tmp_path) == 2

    clean_payload = json.dumps(
        {"tool_name": "mcp__pubmed-mcp__search", "tool_input": {"query": "sepsis lactate clearance"}}
    )
    assert run_pretooluse_hook(clean_payload, repo_root=tmp_path) == 0

    claude_cfg = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    phi_matchers = [
        entry["matcher"]
        for entry in claude_cfg["hooks"]["PreToolUse"]
        if any("phi_egress_guard.py" in h.get("command", "") for h in entry["hooks"])
    ]
    assert phi_matchers and "mcp__.*" in phi_matchers[0]

    agy_cfg = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    agy_matchers = [
        entry["matcher"]
        for entry in agy_cfg["agentfold-control-plane"]["PreToolUse"]
        if any("guard_phi_egress" in h.get("command", "") for h in entry["hooks"])
    ]
    assert agy_matchers and "mcp__.*" in agy_matchers[0]


def test_clinical_binary_sidecar_requires_valid_evidence(tmp_path: Path) -> None:
    img = tmp_path / "scan.nii.gz"
    img_bytes = b"\x1f\x8b\x08\x00fake-nifti"
    img.write_bytes(img_bytes)

    missing = scan_file(img, compliance_profile="vn-pdpl-2025", repo_root=tmp_path)
    assert any(f.rule_id == "PHI_RAW_CLINICAL_BINARY_IN_REPO" for f in missing)

    sidecar = tmp_path / "scan.nii.gz.deid.json"
    sidecar.write_text("{}", encoding="utf-8")
    empty_sc = scan_file(img, compliance_profile="vn-pdpl-2025", repo_root=tmp_path)
    assert any(f.rule_id == "PHI_INVALID_DEID_SIDECAR" for f in empty_sc)

    sidecar.write_text(
        json.dumps(
            {
                "deidentified": True,
                "method": "pydeface",
                "verified_at": "2026-12-16",
                "sha256": hashlib.sha256(img_bytes).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    assert scan_file(img, compliance_profile="vn-pdpl-2025", repo_root=tmp_path) == []


def test_staged_scan_reads_index_blob_not_worktree(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    fake_cccd = "001095" + "012345"
    note = tmp_path / "patient_note.txt"
    note.write_text(f"cccd: {fake_cccd}\n", encoding="utf-8")
    subprocess.run(["git", "add", "patient_note.txt"], cwd=tmp_path, check=True, capture_output=True)
    # Sanitize worktree without restaging: staged blob still has PHI.
    note.write_text("sanitized\n", encoding="utf-8")
    findings = scan_staged_files(tmp_path, compliance_profile="vn-pdpl-2025")
    assert any(f.rule_id == "PHI_VN_CCCD" for f in findings)


def test_repository_has_no_phi_violations() -> None:
    profile = load_compliance_profile(REPO_ROOT)
    findings = scan_paths(list(iter_repo_files(REPO_ROOT)), compliance_profile=profile, repo_root=REPO_ROOT)
    assert findings == [], "\n".join(f.format_line() for f in findings)
