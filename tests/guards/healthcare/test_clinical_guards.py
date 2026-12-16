"""Kiem thu don vi va quet kho cho calc_sandbox_guard va fhir_grounding_gate."""

from __future__ import annotations

from pathlib import Path

from scripts.hooks.calc_sandbox_guard import CalcFinding, scan_calc_file, scan_calc_text
from scripts.hooks.fhir_grounding_gate import validate_fhir_write_payload
from scripts.hooks.phi_egress_guard import iter_repo_files, load_compliance_profile

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_calc_sandbox_guard_rules() -> None:
    prompt_no_sandbox = "Tinh eGFR va lieu mg/kg truc tiep trong cau tra loi."
    assert scan_calc_text(prompt_no_sandbox, "src/agents/triage.py", "none") == []
    assert scan_calc_text(prompt_no_sandbox, "docs/notes.md", "vn-pdpl-2025") == []
    assert len(scan_calc_text(prompt_no_sandbox, "src/agents/triage.py", "vn-pdpl-2025")) == 1

    prompt_with_sandbox = "Goi cong cu medcalc_sandbox de tinh eGFR va lieu mg/kg."
    assert scan_calc_text(prompt_with_sandbox, "src/agents/triage.py", "vn-pdpl-2025") == []


def test_fhir_grounding_gate_rules() -> None:
    ok_draft = {
        "resourceType": "DocumentReference",
        "status": "current",
        "docStatus": "preliminary",
        "meta": {"source": "urn:ambient-scribe:session-001"},
    }
    assert validate_fhir_write_payload("fhir_create", ok_draft) == []

    ok_signed = {
        "resourceType": "DiagnosticReport",
        "status": "final",
        "derivedFrom": [{"reference": "Observation/lab-01"}],
        "authenticator": {
            "reference": "Practitioner/dr-01",
            "identifier": {"system": "urn:vn:moh:cchn", "value": "001234/BYT-CCHN"},
        },
    }
    assert validate_fhir_write_payload("fhir_update", ok_signed) == []

    ok_sig_ext = {
        "resourceType": "Procedure",
        "status": "completed",
        "basedOn": [{"reference": "ServiceRequest/sr-01"}],
        "extension": [
            {
                "url": "http://fhir.hl7.org.vn/StructureDefinition/clinician-signature",
                "valueSignature": {
                    "who": {"reference": "Practitioner/bs-02"},
                    "data": "c2lnbmF0dXJlLWRhdGEtMDE=",
                },
            }
        ],
    }
    assert validate_fhir_write_payload("fhir_create", ok_sig_ext) == []

    unverified_auth = {
        "resourceType": "Encounter",
        "status": "completed",
        "basedOn": [{"reference": "Appointment/apt-01"}],
        "authenticator": {"reference": "Practitioner/not-verified"},
    }
    assert any(
        "FHIR_FINAL_WRITE_WITHOUT_SIGNOFF" in i for i in validate_fhir_write_payload("fhir_create", unverified_auth)
    )

    bare_ext = {
        "resourceType": "MedicationStatement",
        "status": "active",
        "derivedFrom": [{"reference": "MedicationRequest/mr-01"}],
        "extension": [{"url": "http://example.org/signature"}],
    }
    assert any("FHIR_FINAL_WRITE_WITHOUT_SIGNOFF" in i for i in validate_fhir_write_payload("fhir_create", bare_ext))

    proc_no_prov = {"resourceType": "Procedure", "status": "completed"}
    proc_issues = validate_fhir_write_payload("fhir_create", proc_no_prov)
    assert any("FHIR_MISSING_PROVENANCE" in i for i in proc_issues)
    assert any("FHIR_FINAL_WRITE_WITHOUT_SIGNOFF" in i for i in proc_issues)

    bad_final = {
        "resourceType": "DiagnosticReport",
        "status": "final",
    }
    issues = validate_fhir_write_payload("fhir_create", bad_final)
    assert any("FHIR_MISSING_PROVENANCE" in i for i in issues)
    assert any("FHIR_FINAL_WRITE_WITHOUT_SIGNOFF" in i for i in issues)

    assert validate_fhir_write_payload("fhir_search", {"resourceType": "Patient"}) == []


def test_repo_agent_code_passes_calc_sandbox_guard() -> None:
    profile = load_compliance_profile(REPO_ROOT)
    findings: list[CalcFinding] = []
    for path in iter_repo_files(REPO_ROOT):
        findings.extend(scan_calc_file(path, compliance_profile=profile, repo_root=REPO_ROOT))
    assert findings == [], "\n".join(f.format_line() for f in findings)
