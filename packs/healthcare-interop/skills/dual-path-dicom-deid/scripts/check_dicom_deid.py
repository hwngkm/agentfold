#!/usr/bin/env python3
"""Deterministic DICOM PS3.15 De-Identification Validator (pure-stdlib).

Supports both DICOM Part 10 binary files (.dcm/.dicom) and JSON metadata dumps (.json).
Checks:
1. (0012,0062) PatientIdentityRemoved == "YES"
2. (0012,0063) DeidentificationMethod is non-empty
3. (0028,0301) BurnedInAnnotation == "NO" (flags potential burned-in text risk otherwise)
4. Residual identity attributes (PatientName, PatientID, PatientBirthDate,
   InstitutionName, ReferringPhysicianName) do not contain unredacted values.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SAFE_REDACTED_VALUES = frozenset({"", "ANONYMOUS", "ANON", "REDACTED", "REMOVED", "UNKNOWN", "DEIDENTIFIED", "NONE"})

IDENTITY_TAGS = (
    (0x0010, 0x0010, "PatientName"),
    (0x0010, 0x0020, "PatientID"),
    (0x0010, 0x0030, "PatientBirthDate"),
    (0x0008, 0x0080, "InstitutionName"),
    (0x0008, 0x0090, "ReferringPhysicianName"),
)


def _find_dicom_tag_ascii(buf: bytes, group: int, elem: int) -> str | None:
    tag_le = struct.pack("<HH", group, elem)
    idx = buf.find(tag_le, 132)
    if idx == -1 or idx + 8 > len(buf):
        return None
    vr = buf[idx + 4 : idx + 6]
    if vr in (b"CS", b"LO", b"SH", b"PN", b"UI", b"DA", b"AE"):
        length = struct.unpack("<H", buf[idx + 6 : idx + 8])[0]
        if length <= 128 and idx + 8 + length <= len(buf):
            return buf[idx + 8 : idx + 8 + length].decode("ascii", errors="ignore").strip()
    length = struct.unpack("<I", buf[idx + 4 : idx + 8])[0]
    if 0 < length <= 128 and idx + 8 + length <= len(buf):
        return buf[idx + 8 : idx + 8 + length].decode("ascii", errors="ignore").strip()
    return None


def check_dicom_metadata(meta: Mapping[str, Any]) -> list[str]:
    """Validate a dict of DICOM de-identification metadata tags."""
    issues: list[str] = []

    pid_removed = str(meta.get("PatientIdentityRemoved") or "").strip().upper()
    if pid_removed != "YES":
        issues.append("DICOM_IDENTITY_NOT_REMOVED: (0012,0062) PatientIdentityRemoved must be 'YES'.")

    deid_method = str(meta.get("DeidentificationMethod") or "").strip()
    if not deid_method:
        issues.append("DICOM_MISSING_DEID_METHOD: (0012,0063) DeidentificationMethod must be non-empty.")

    burned_in = str(meta.get("BurnedInAnnotation") or "").strip().upper()
    if burned_in != "NO":
        issues.append("DICOM_BURNED_IN_RISK: (0028,0301) BurnedInAnnotation must be 'NO' after pixel OCR/redaction.")

    for _g, _e, key in IDENTITY_TAGS:
        raw_val = meta.get(key)
        if raw_val is None:
            continue
        cleaned = str(raw_val).replace("^", "").strip().upper()
        if cleaned not in SAFE_REDACTED_VALUES:
            issues.append(f"DICOM_RESIDUAL_IDENTITY: tag {key} still contains unredacted value.")

    return issues


def check_dicom_bytes(data: bytes) -> list[str]:
    """Extract PS3.15 tags from DICOM Part 10 bytes and validate them."""
    if len(data) < 132 or data[128:132] != b"DICM":
        return ["DICOM_INVALID_PREAMBLE: missing DICOM Part 10 'DICM' preamble."]

    meta: dict[str, Any] = {
        "PatientIdentityRemoved": _find_dicom_tag_ascii(data, 0x0012, 0x0062) or "",
        "DeidentificationMethod": _find_dicom_tag_ascii(data, 0x0012, 0x0063) or "",
        "BurnedInAnnotation": _find_dicom_tag_ascii(data, 0x0028, 0x0301) or "",
    }
    for group, elem, key in IDENTITY_TAGS:
        val = _find_dicom_tag_ascii(data, group, elem)
        if val is not None:
            meta[key] = val

    return check_dicom_metadata(meta)


def check_dicom_file(path: Path) -> list[str]:
    """Validate a DICOM binary file or JSON metadata dump."""
    if not path.is_file():
        return [f"DICOM_FILE_NOT_FOUND: {path}"]
    if path.suffix.lower() == ".json":
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return [f"DICOM_INVALID_JSON: {exc}"]
        if not isinstance(loaded, dict):
            return ["DICOM_INVALID_JSON: root must be a JSON object."]
        return check_dicom_metadata(loaded)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [f"DICOM_READ_ERROR: {exc}"]
    return check_dicom_bytes(raw[:262144])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate DICOM PS3.15 de-identification metadata")
    parser.add_argument("files", nargs="+", help="DICOM (.dcm/.dicom) or metadata (.json) files")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    results: dict[str, list[str]] = {}
    has_error = False
    for raw_path in args.files:
        issues = check_dicom_file(Path(raw_path))
        results[raw_path] = issues
        if issues:
            has_error = True

    if args.as_json:
        sys.stdout.write(json.dumps({"ok": not has_error, "results": results}, indent=2) + "\n")
    else:
        for fname, issues in results.items():
            if issues:
                sys.stderr.write(f"FAIL {fname}:\n")
                for issue in issues:
                    sys.stderr.write(f"  - {issue}\n")
            else:
                sys.stdout.write(f"OK {fname}\n")

    return 1 if has_error else 0


if __name__ == "__main__":
    raise SystemExit(main())


# ---------------------------------------------------------------------------
# v2.1 Upgrades: Dual-Path On-Prem OCR/VLM (MIDI-B), CID 7050, UID & Date-Shift Consistency
# ---------------------------------------------------------------------------

CID_7050_RE = re.compile(r"\b11310[0-9]\b|\b11311[0-2]\b")


def check_dicom_series_bundle(
    instances: Sequence[Mapping[str, Any]],
    *,
    pixel_scan_report: Mapping[str, Any] | None = None,
) -> list[str]:
    """Kiểm định sâu chuỗi ca chụp DICOM: header PS3.15 + CID 7050 + quét pixel OCR/VLM + nhất quán UID & dịch ngày."""
    issues: list[str] = []
    study_uids: set[str] = set()
    shift_days: set[int] = set()

    for idx, meta in enumerate(instances, start=1):
        for err in check_dicom_metadata(meta):
            issues.append(f"instance[{idx}]: {err}")
        code_seq = str(meta.get("DeidentificationMethodCodeSequence") or "")
        if code_seq and not CID_7050_RE.search(code_seq):
            issues.append(
                f"instance[{idx}]: DICOM_INVALID_CID7050: (0012,0064) phải dùng mã chuẩn CID 7050 (113100-113112)."
            )
        if meta.get("StudyInstanceUID"):
            study_uids.add(str(meta["StudyInstanceUID"]))
        if "DateShiftDays" in meta and meta["DateShiftDays"] is not None:
            try:
                shift_days.add(int(meta["DateShiftDays"]))
            except (TypeError, ValueError):
                issues.append(f"instance[{idx}]: DICOM_INVALID_DATE_SHIFT: DateShiftDays phải là số nguyên.")

    if len(study_uids) > 1:
        issues.append(
            f"DICOM_INCONSISTENT_STUDY_UID: cùng một ca chụp có {len(study_uids)} StudyInstanceUID khác nhau."
        )
    if len(shift_days) > 1:
        issues.append(
            f"DICOM_INCONSISTENT_DATE_SHIFT: cùng một bệnh nhân có nhiều độ lệch ngày khác nhau ({sorted(shift_days)})."
        )

    if pixel_scan_report is not None:
        engine = str(pixel_scan_report.get("engine") or "").strip()
        deployment = str(pixel_scan_report.get("deployment") or "").strip().lower()
        unredacted_boxes = int(pixel_scan_report.get("unredacted_phi_boxes") or 0)
        if not engine:
            issues.append("DICOM_PIXEL_SCAN_MISSING_ENGINE: thiếu tên bộ quét pixel OCR/VLM tại chỗ.")
        if deployment != "local":
            issues.append(
                "DICOM_PIXEL_SCAN_NOT_LOCAL: đường ống quét pixel OCR/VLM (MIDI-B) bắt buộc chạy tại chỗ (`deployment: local`)."
            )
        if unredacted_boxes > 0:
            issues.append(
                f"DICOM_PIXEL_BURNED_IN_PHI_FOUND: còn {unredacted_boxes} vùng chữ PHI đốt trên pixel chưa xóa."
            )

    return issues
