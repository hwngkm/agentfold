"""Deterministic validator tests for dual-path-dicom-deid and bhyt-xml130-qd697-mapping."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]


def _load(rel: str, mod_name: str) -> ModuleType:
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_DICOM_MOD = _load(
    "packs/healthcare-interop/skills/dual-path-dicom-deid/scripts/check_dicom_deid.py",
    "check_dicom_deid",
)
_BHYT_MOD = _load(
    "packs/healthcare-interop/skills/bhyt-xml130-qd697-mapping/scripts/validate_bhyt_xml.py",
    "validate_bhyt_xml",
)


def test_dicom_deid_validator_positive_and_seeded_phi() -> None:
    clean = {
        "PatientIdentityRemoved": "YES",
        "DeidentificationMethod": "DICOM PS3.15 Basic Profile + OCR",
        "BurnedInAnnotation": "NO",
        "PatientName": "ANONYMOUS",
        "PatientID": "",
    }
    assert _DICOM_MOD.check_dicom_metadata(clean) == []

    seeded = {
        "PatientIdentityRemoved": "YES",
        "DeidentificationMethod": "",
        "BurnedInAnnotation": "YES",
        "PatientName": "TRAN^VAN^B",
    }
    issues = _DICOM_MOD.check_dicom_metadata(seeded)
    assert any("DICOM_MISSING_DEID_METHOD" in i for i in issues)
    assert any("DICOM_BURNED_IN_RISK" in i for i in issues)
    assert any("DICOM_RESIDUAL_IDENTITY" in i for i in issues)


def test_bhyt_xml_validator_positive_and_negative() -> None:
    good_ma_the = "DN401" + "0000000001"
    good_xml = f"""<GIAMDINHHS>
      <TONG_HOP>
        <MA_LK>LK20260001</MA_LK>
        <MA_THE>{good_ma_the}</MA_THE>
        <NGAY_VAO>202612010800</NGAY_VAO>
        <NGAY_RA>202612031000</NGAY_RA>
        <MA_LOAI_KCB>3</MA_LOAI_KCB>
        <MA_CSKCB>01001</MA_CSKCB>
      </TONG_HOP>
      <CHI_TIET_THUOC>
        <MA_LK>LK20260001</MA_LK>
        <MA_NHOM>4</MA_NHOM>
        <NGUON_CTRA>1</NGUON_CTRA>
        <THANH_TIEN_BV>120000</THANH_TIEN_BV>
      </CHI_TIET_THUOC>
    </GIAMDINHHS>"""
    assert _BHYT_MOD.validate_bhyt_xml_text(good_xml) == []

    bad_xml = """<GIAMDINHHS>
      <TONG_HOP>
        <MA_LK>LK1</MA_LK>
        <SO_HOA_DON>HD-0099</SO_HOA_DON>
      </TONG_HOP>
      <CHI_TIET_THUOC>
        <MA_LK>LK2</MA_LK>
        <MA_NHOM>99</MA_NHOM>
      </CHI_TIET_THUOC>
    </GIAMDINHHS>"""
    issues = _BHYT_MOD.validate_bhyt_xml_text(bad_xml)
    assert any("BHYT_INVOICE_MIXED_IN_CLAIM" in i for i in issues)
    assert any("BHYT_XML1_MISSING_TAG" in i for i in issues)
    assert any("BHYT_LINE_MA_LK_MISMATCH" in i for i in issues)
    assert any("BHYT_INVALID_MA_NHOM" in i for i in issues)
