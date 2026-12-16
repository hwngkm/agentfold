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

NON_CLINICAL_RESOURCE_TYPES = frozenset(
    {
        "Patient",
        "Practitioner",
        "PractitionerRole",
        "Organization",
        "Location",
        "Device",
        "CodeSystem",
        "ValueSet",
        "ConceptMap",
        "StructureDefinition",
        "CapabilityStatement",
        "SearchParameter",
        "OperationDefinition",
        "Provenance",
        "AuditEvent",
        "Bundle",
        "Parameters",
        "Subscription",
        "Binary",
    }
)

FINAL_STATUSES = {"final", "active", "completed", "amended"}
VALID_PRACTITIONER_REF_RE = re.compile(r"^Practitioner(?:Role)?/[A-Za-z0-9._-]{2,64}$")
UNVERIFIED_SIGNER_TOKENS = (
    "not-verified",
    "unverified",
    "placeholder",
    "unknown",
    "todo",
    "tbd",
    "fake",
    "dummy",
    "agent",
    "bot",
)


def _is_valid_practitioner_ref(ref: Any) -> bool:
    if not isinstance(ref, str):
        return False
    cleaned = ref.strip()
    if not VALID_PRACTITIONER_REF_RE.match(cleaned):
        return False
    lowered = cleaned.lower()
    return not any(tok in lowered for tok in UNVERIFIED_SIGNER_TOKENS)


def _has_valid_signature_extension(extensions: Any) -> bool:
    if not isinstance(extensions, list):
        return False
    for ext in extensions:
        if not isinstance(ext, dict):
            continue
        url = str(ext.get("url", "")).lower()
        if "signature" not in url and "signoff" not in url:
            continue
        vs = ext.get("valueSignature")
        if isinstance(vs, dict):
            who = vs.get("who")
            who_ref = who.get("reference") if isinstance(who, dict) else None
            sig_data = str(vs.get("data") or "").strip()
            if _is_valid_practitioner_ref(who_ref) and len(sig_data) >= 8:
                return True
        for val_key in ("valueString", "valueBase64Binary"):
            val = str(ext.get(val_key) or "").strip()
            if len(val) >= 8:
                return True
    return False


def _has_valid_clinician_signoff(resource: dict[str, Any]) -> bool:
    """Xac minh bang chung ky duyet lam sang hop le (khong chap nhan stub/placeholder)."""
    has_sig_ext = _has_valid_signature_extension(resource.get("extension"))

    clinician_sig = resource.get("clinician_signature")
    if isinstance(clinician_sig, dict):
        signer = clinician_sig.get("signer") or clinician_sig.get("who")
        if isinstance(signer, dict):
            signer = signer.get("reference")
        sig_val = str(
            clinician_sig.get("signature") or clinician_sig.get("data") or clinician_sig.get("token") or ""
        ).strip()
        if _is_valid_practitioner_ref(signer) and len(sig_val) >= 8:
            return True

    auth = resource.get("authenticator")
    if isinstance(auth, dict) and _is_valid_practitioner_ref(auth.get("reference")):
        ident = auth.get("identifier")
        has_ident = isinstance(ident, dict) and bool(str(ident.get("value") or "").strip())
        sig_field = resource.get("signature")
        sig_items = sig_field if isinstance(sig_field, list) else ([sig_field] if isinstance(sig_field, dict) else [])
        has_sig_obj = any(
            isinstance(item, dict) and bool(str(item.get("data") or item.get("sigFormat") or "").strip())
            for item in sig_items
        )
        if has_ident or has_sig_obj or has_sig_ext:
            return True

    return has_sig_ext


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
    if not rtype:
        return ["FHIR_WRITE_MISSING_RESOURCE_TYPE: payload thieu truong resourceType hop le."]
    if rtype in NON_CLINICAL_RESOURCE_TYPES:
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

    if is_final and not _has_valid_clinician_signoff(resource):
        issues.append(
            f"FHIR_FINAL_WRITE_WITHOUT_SIGNOFF: {rtype} (status='{status or doc_status}') "
            "khong duoc ghi trang thai chot khi thieu authenticator da xac minh / chu ky bac si; "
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
