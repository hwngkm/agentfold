#!/usr/bin/env python3
"""FHIR Grounding & Human Sign-Off Gate cho agentfold.

Chot chan PreToolUse cho cac cong cu MCP ghi vao EHR/FHIR (fhir_create, fhir_update,
ehr_write...). Bat buoc:
1. Moi tai nguyen lam sang ghi moi/cap nhat phai co truy vet nguon (meta.source,
   derivedFrom, basedOn, supportingInfo hoac provenance).
2. Khong duoc ghi thang trang thai final/completed/active neu thieu xac nhan cua
   nhan vien y te (authenticator / clinician_signature / extension chu ky) theo
   dinh huong Dieu 3 Thong tu 13/2025/TT-BYT [CAN-KIEM-CHUNG].
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_HOOK_DIR = Path(__file__).resolve().parent
if str(_HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOK_DIR))

from phi_egress_guard import (  # noqa: E402
    extract_hook_payload,
    load_compliance_profile,
)

FHIR_WRITE_TOOL_RE = re.compile(r"(?i)(?:fhir[_-]?(?:create|update|patch|write|post|put)|ehr[_-]?write)")

CLINICAL_RESOURCE_TYPES = {
    "DocumentReference",
    "DiagnosticReport",
    "Condition",
    "MedicationRequest",
    "CarePlan",
    "Observation",
    "Composition",
}

FINAL_STATUSES = {"final", "active", "completed", "amended"}


def validate_fhir_write_payload(tool_name: str, payload: dict[str, Any]) -> list[str]:
    """Ham thuan kiem tra payload ghi FHIR truoc khi cho phep thuc thi."""
    if not FHIR_WRITE_TOOL_RE.search(tool_name or ""):
        return []

    raw_payload: Any = payload.get("Arguments", payload)
    if not isinstance(raw_payload, dict):
        raw_payload = payload

    resource: Any = raw_payload.get("resource", raw_payload)
    if not isinstance(resource, dict):
        return ["FHIR_WRITE_INVALID_RESOURCE: payload phai la doi tuong FHIR hop le."]

    rtype = str(resource.get("resourceType") or raw_payload.get("resourceType") or "").strip()
    if rtype not in CLINICAL_RESOURCE_TYPES:
        return []

    issues: list[str] = []

    meta = resource.get("meta")
    has_provenance = bool(
        resource.get("provenance")
        or resource.get("basedOn")
        or resource.get("derivedFrom")
        or resource.get("supportingInfo")
        or (isinstance(meta, dict) and meta.get("source"))
    )
    if not has_provenance:
        issues.append(
            f"FHIR_MISSING_PROVENANCE: {rtype} thieu truong truy vet nguon "
            "(meta.source, derivedFrom, basedOn, supportingInfo hoac provenance)."
        )

    status = str(resource.get("status", "")).strip().lower()
    doc_status = str(resource.get("docStatus", "")).strip().lower()
    is_final = (status in FINAL_STATUSES) or (doc_status == "final")

    extensions = resource.get("extension")
    has_sig_ext = isinstance(extensions, list) and any(
        isinstance(ext, dict)
        and ("signature" in str(ext.get("url", "")).lower() or "signoff" in str(ext.get("url", "")).lower())
        for ext in extensions
    )
    has_clinician_signoff = bool(resource.get("authenticator") or resource.get("clinician_signature") or has_sig_ext)

    if is_final and not has_clinician_signoff:
        issues.append(
            f"FHIR_FINAL_WRITE_WITHOUT_SIGNOFF: {rtype} (status='{status or doc_status}') "
            "khong duoc ghi trang thai chot khi thieu authenticator/chu ky bac si; "
            "hay ghi duoi trang thai draft/preliminary de cho duyet."
        )

    return issues


def run_pretooluse_hook(raw_stdin: str, repo_root: Path | None = None) -> int:
    if os.environ.get("AGENTCTL_HOOKS", "").strip().lower() == "off":
        return 0
    if not raw_stdin.strip():
        return 0

    root = repo_root or Path.cwd()
    profile = load_compliance_profile(root)
    if profile == "none":
        return 0

    tool_name, tool_input = extract_hook_payload(raw_stdin)
    if not tool_name or not tool_input:
        return 0

    issues = validate_fhir_write_payload(tool_name, tool_input)
    if issues:
        sys.stderr.write("fhir_grounding_gate: chan thao tac ghi FHIR khong dat yeu cau truy vet/duyet lam sang.\n")
        for msg in issues:
            sys.stderr.write(f"  - {msg}\n")
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FHIR Grounding & Human Sign-Off Gate")
    parser.add_argument("--hook", action="store_true", help="Chay che do PreToolUse hook.")
    parser.add_argument("--root", default=".", help="Thu muc goc kho luu tru.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        raw = sys.stdin.read()
    except (OSError, UnicodeDecodeError):
        return 0
    return run_pretooluse_hook(raw, repo_root=root)


if __name__ == "__main__":
    raise SystemExit(main())
