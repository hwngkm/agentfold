"""Guard & regression tests for hwngkm/agentfold v2.0.1 -> v2.2 upgrade bundle."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

from scripts.hooks._win_safe import is_within_real_root
from scripts.hooks.phi_egress_guard import (
    check_encrypted_cross_border_egress,
    parse_dpia_filing_ref,
    scan_ai_inference_output,
)
from tools.agentctl.evidence_antitamper import evaluate_diff_tamper

ROOT = Path(__file__).resolve().parents[2]


def _load(rel: str, name: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_antitamper_blocks_self_modified_tests_and_accepts_independent_signoff() -> None:
    tampered_diff = (
        "diff --git a/tests/unit/test_calc.py b/tests/unit/test_calc.py\n"
        "--- a/tests/unit/test_calc.py\n"
        "+++ b/tests/unit/test_calc.py\n"
        "-    assert score == 10\n"
        "+    pass\n"
    )
    rep = evaluate_diff_tamper(["tests/unit/test_calc.py"], tampered_diff, signoff=None)
    assert rep.requires_independent_signoff is True
    assert rep.signoff_valid is False
    assert rep.assertions_removed == 1

    self_sign = {"author_role": "implementer", "reviewer_role": "implementer", "approved": True, "fingerprint": "abc"}
    rep2 = evaluate_diff_tamper(
        ["tests/unit/test_calc.py"], tampered_diff, signoff=self_sign, expected_fingerprint="abc"
    )
    assert rep2.signoff_valid is False

    ind_sign = {"author_role": "implementer", "reviewer_role": "reviewer", "approved": True, "fingerprint": "abc"}
    rep3 = evaluate_diff_tamper(
        ["tests/unit/test_calc.py"], tampered_diff, signoff=ind_sign, expected_fingerprint="abc"
    )
    assert rep3.signoff_valid is True


def test_cwe59_and_pdpl91_encrypted_egress_and_nd356_ai_output(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    ok, err = is_within_real_root(repo, outside / "secret.txt")
    assert ok is False and err is not None and "CWE59" in err

    payload = "Sending AES-256 encrypted_phi patient batch to https://api.openai.com/v1/responses"
    blocked = check_encrypted_cross_border_egress(payload, compliance_profile="vn-pdpl-2025", dpia_tia_filing_ref=None)
    assert any(f.rule_id == "PDPL91_ENCRYPTED_EGRESS_MISSING_DPIA" for f in blocked)

    ref = parse_dpia_filing_ref("dpia_tia_filing_ref: A05-DPIA-2026-0091\n")
    assert ref == "A05-DPIA-2026-0091"
    allowed = check_encrypted_cross_border_egress(payload, compliance_profile="vn-pdpl-2025", dpia_tia_filing_ref=ref)
    assert allowed == []

    ai_out = scan_ai_inference_output("predicted_identity: NGUYEN_VAN_A, risk=0.88")
    assert any(f.rule_id == "ND356_ART10_AI_INFERENCE_REID" for f in ai_out)


def test_vncore_v0100_and_bhyt_14_tables_and_dicom_and_map_and_vram() -> None:
    vnc = _load("packs/healthcare-interop/skills/vn-core-fhir-conformance/scripts/validate_vncore_ci.py", "vnc22")
    bad_bundle = {
        "resourceType": "Bundle",
        "entry": [
            {"resource": {"resourceType": "Patient", "identifier": []}},
            {
                "resource": {
                    "resourceType": "Claim",
                    "meta": {"profile": ["http://fhir.hl7.org.vn/core/StructureDefinition/VNCoreCostStatement"]},
                }
            },
        ],
    }
    findings = vnc.validate_vncore_v0100_contracts("java -jar validator_cli.jar -tx n/a", bad_bundle)
    ids = {f.rule_id for f in findings}
    assert "VNCORE_TXMODE_NA_INVALID_EVIDENCE" in ids
    assert "VNCORE_PATIENT_IDENTIFIER_MINIMUM" in ids
    assert "VNCORE_QD697_WRONG_RESOURCE" in ids

    bhyt = _load("packs/healthcare-interop/skills/bhyt-xml130-qd697-mapping/scripts/validate_bhyt_xml.py", "bhyt22")
    xml_bad = (
        "<GIAMDINHHS><TONG_HOP><MA_LK>LK1</MA_LK><MA_THE>" + "DN401" + "0000000001</MA_THE>"
        "<NGAY_VAO>202612010800</NGAY_VAO><NGAY_RA>202612020800</NGAY_RA><MA_LOAI_KCB>3</MA_LOAI_KCB><MA_CSKCB>01001</MA_CSKCB></TONG_HOP>"
        "<XML12><MA_LK>LK1</MA_LK></XML12><XML13><MA_LK>LK1</MA_LK></XML13></GIAMDINHHS>"
    )
    b_issues = bhyt.validate_bhyt_full_package(xml_bad, require_digital_signature=True)
    assert any("BHYT_XML12_FORBIDDEN_IN_ROUTINE_KBCB" in x for x in b_issues)
    assert any("BHYT_XML13_MISSING_TAG" in x for x in b_issues)
    assert any("BHYT_QD697_MISSING_DIGITAL_SIGNATURE" in x for x in b_issues)

    dcm = _load("packs/healthcare-interop/skills/dual-path-dicom-deid/scripts/check_dicom_deid.py", "dcm22")
    d_issues = dcm.check_dicom_series_bundle(
        [
            {
                "PatientIdentityRemoved": "YES",
                "DeidentificationMethod": "PS3.15",
                "BurnedInAnnotation": "NO",
                "StudyInstanceUID": "1.2.3",
                "DateShiftDays": -14,
            }
        ],
        pixel_scan_report={"engine": "qwen2.5-vl-local", "deployment": "cloud", "unredacted_phi_boxes": 2},
    )
    assert any("DICOM_PIXEL_SCAN_NOT_LOCAL" in x for x in d_issues)
    assert any("DICOM_PIXEL_BURNED_IN_PHI_FOUND" in x for x in d_issues)

    mval = _load("packs/clinical-ai-ml/skills/monai-deploy-map-pipeline/scripts/validate_map_manifest.py", "map22")
    manifest = yaml.safe_load(
        (ROOT / "packs/clinical-ai-ml/skills/monai-deploy-map-pipeline/assets/map_manifest.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert mval.validate_map_iec81001_security(manifest) == []

    vram = _load("packs/clinical-ai-ml/skills/onprem-clinical-inference-sizing/scripts/estimate_vram_kv.py", "vram22")
    rec = vram.recommend_inference_topology(
        prefix_overlap_ratio=0.75, gpu_vram_gb=48, modality="pathology-wsi", has_local_nvme=False
    )
    assert "SGLang" in str(rec["recommended_engine"])
    assert rec["ok"] is False
