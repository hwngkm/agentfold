#!/usr/bin/env python3
"""Deterministic BHYT XML1-XML15 & QD 697 12-Group Cost Table Validator (pure-stdlib).

Validates:
1. Well-formed XML payload.
2. Required XML1 encounter/claim tags (MA_LK, MA_THE or SO_CCCD, NGAY_VAO, NGAY_RA, MA_LOAI_KCB, MA_CSKCB).
3. XML2/XML3 cost line tags (MA_LK, NGUON_CTRA, THANH_TIEN_BV or THANH_TIEN_BH) and valid
   QD 697 MA_NHOM group codes (1..18) when MA_NHOM is present.
4. Separation check: rejects administrative invoice fields (SO_HOA_DON, MA_SO_THUE, KY_HIEU_HOA_DON)
   embedded inside clinical Claim/XML1-XML3 records.
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

XML1_REQUIRED_ALL = ("MA_LK", "NGAY_VAO", "NGAY_RA", "MA_LOAI_KCB", "MA_CSKCB")
XML1_IDENTITY_ANY = ("MA_THE", "SO_CCCD", "MA_THE_BHYT")
COST_LINE_TAGS = ("CHI_TIET_THUOC", "CHI_TIET_DVKT", "XML2", "XML3")
ADMIN_INVOICE_LEAK_TAGS = ("SO_HOA_DON", "MA_SO_THUE", "KY_HIEU_HOA_DON")
VALID_MA_NHOM = frozenset(str(i) for i in range(1, 19))


def _text(node: ET.Element, tag: str) -> str:
    child = node.find(f".//{tag}")
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def validate_bhyt_xml_text(xml_text: str) -> list[str]:
    """Validate a BHYT XML1-XML15 / QD 697 payload string."""
    issues: list[str] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return [f"BHYT_XML_PARSE_ERROR: {exc}"]

    for leak_tag in ADMIN_INVOICE_LEAK_TAGS:
        if _text(root, leak_tag):
            issues.append(
                f"BHYT_INVOICE_MIXED_IN_CLAIM: administrative invoice tag `{leak_tag}` must stay in QD 697 Invoice, not Claim XML."
            )

    xml1_node = root.find(".//TONG_HOP")
    if xml1_node is None:
        xml1_node = root.find(".//XML1")
    if xml1_node is None:
        xml1_node = root
    for req in XML1_REQUIRED_ALL:
        if not _text(xml1_node, req):
            issues.append(f"BHYT_XML1_MISSING_TAG: required tag `{req}` is missing or empty.")

    if not any(_text(xml1_node, alt) for alt in XML1_IDENTITY_ANY):
        issues.append("BHYT_XML1_MISSING_IDENTITY: at least one of MA_THE, MA_THE_BHYT, or SO_CCCD is required.")

    ma_lk = _text(xml1_node, "MA_LK")
    for line_tag in COST_LINE_TAGS:
        for idx, line in enumerate(root.findall(f".//{line_tag}"), start=1):
            line_lk = _text(line, "MA_LK")
            if ma_lk and line_lk and line_lk != ma_lk:
                issues.append(f"BHYT_LINE_MA_LK_MISMATCH: {line_tag}[{idx}] MA_LK='{line_lk}' != XML1 '{ma_lk}'.")
            if not _text(line, "NGUON_CTRA"):
                issues.append(f"BHYT_LINE_MISSING_NGUON_CTRA: {line_tag}[{idx}] missing NGUON_CTRA.")
            if not (_text(line, "THANH_TIEN_BV") or _text(line, "THANH_TIEN_BH")):
                issues.append(f"BHYT_LINE_MISSING_AMOUNT: {line_tag}[{idx}] missing THANH_TIEN_BV/THANH_TIEN_BH.")
            ma_nhom = _text(line, "MA_NHOM")
            if ma_nhom and ma_nhom not in VALID_MA_NHOM:
                issues.append(f"BHYT_INVALID_MA_NHOM: {line_tag}[{idx}] MA_NHOM='{ma_nhom}' outside QD 697 1..18.")

    return issues


def validate_bhyt_xml_file(path: Path) -> list[str]:
    if not path.is_file():
        return [f"BHYT_FILE_NOT_FOUND: {path}"]
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"BHYT_READ_ERROR: {exc}"]
    return validate_bhyt_xml_text(content)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate BHYT XML1-XML15 and QD 697 separation")
    parser.add_argument("files", nargs="+", help="XML files to validate")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    results: dict[str, list[str]] = {}
    has_error = False
    for raw_path in args.files:
        issues = validate_bhyt_xml_file(Path(raw_path))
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
