"""Loi kiem thu CI cho VN Core FHIR v0.10.0 (bay SemVer, SHA-256 va diem mu do thi)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import yaml

from scripts import packs as packs_mod
from tests.guards.healthcare.test_mcp_profiles import validate_mcp_against_profiles

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_SCRIPT = (
    REPO_ROOT
    / "packs"
    / "healthcare-interop"
    / "skills"
    / "vn-core-fhir-conformance"
    / "scripts"
    / "validate_vncore_ci.py"
)


def _load_validator() -> ModuleType:
    assert VALIDATOR_SCRIPT.is_file(), f"Thieu script: {VALIDATOR_SCRIPT}"
    spec = importlib.util.spec_from_file_location("validate_vncore_ci", VALIDATOR_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_blocks_vncore_semver_and_registry_traps() -> None:
    mod = _load_validator()

    bad_latest = "dependencies:\n  hl7.fhir.vn.core: hl7.fhir.vn.core#latest\n"
    assert any(
        f.rule_id == "VNCORE_SEMVER_TRAP_UNPINNED" for f in mod.validate_package_config(bad_latest, "sushi-config.yaml")
    )

    bad_2024 = "canonical: http://fhir.ehealth.gov.vn/core/StructureDefinition/Patient\n"
    assert any(f.rule_id == "VNCORE_LEGACY_2024_PACKAGE" for f in mod.validate_package_config(bad_2024, "ig.yaml"))

    bad_unpinned_cli = "java -jar validator_cli.jar sample.json -ig hl7.fhir.vn.core\n"
    assert any(
        f.rule_id == "VNCORE_SEMVER_TRAP_UNPINNED" for f in mod.validate_package_config(bad_unpinned_cli, "ci.yml")
    )

    bad_registry_0100 = "java -jar validator_cli.jar sample.json -ig hl7.fhir.vn.core#0.10.0\n"
    assert any(
        f.rule_id == "VNCORE_REGISTRY_NOT_MIRRORED" for f in mod.validate_package_config(bad_registry_0100, "ci.yml")
    )

    good_local_tgz = "java -jar validator_cli.jar sample.json -ig ./vendor/hl7.fhir.vn.core.base-0.10.0.tgz\n"
    assert mod.validate_package_config(good_local_tgz, "ci.yml") == []


def test_tgz_lockfile_sha256_verification(tmp_path: Path) -> None:
    mod = _load_validator()
    tgz_file = tmp_path / "hl7.fhir.vn.core.base-0.10.0.tgz"
    payload = b"synthetic-vncore-tgz-bytes"
    tgz_file.write_bytes(payload)
    good_sha = hashlib.sha256(payload).hexdigest()

    lock_ok = {
        "packages": [
            {
                "id": "hl7.fhir.vn.core.base",
                "version": "0.10.0",
                "file": tgz_file.name,
                "sha256": good_sha,
            }
        ]
    }
    assert mod.verify_tgz_lockfile(lock_ok, tmp_path) == []

    lock_bad = {
        "packages": [
            {
                "id": "hl7.fhir.vn.core.base",
                "version": "0.10.0",
                "file": tgz_file.name,
                "sha256": "0" * 64,
            }
        ]
    }
    assert any(f.rule_id == "VNCORE_SHA256_MISMATCH" for f in mod.verify_tgz_lockfile(lock_bad, tmp_path))


def test_bundle_graph_catches_single_resource_blind_spots() -> None:
    mod = _load_validator()
    synthetic_id = "001095" + "000001"
    synthetic_ins = "01234" + "56789"

    valid_bundle = {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {
                "resource": {
                    "resourceType": "Patient",
                    "id": "p1",
                    "identifier": [
                        {"system": "http://fhir.hl7.org.vn/core/sid/cccd", "value": synthetic_id},
                    ],
                }
            },
            {
                "resource": {
                    "resourceType": "Coverage",
                    "id": "cov1",
                    "beneficiary": {"reference": "Patient/p1"},
                    "identifier": [
                        {"system": "http://fhir.hl7.org.vn/core/sid/bhyt", "value": synthetic_ins},
                    ],
                    "period": {"start": "2026-01-01", "end": "2026-12-31"},
                }
            },
            {
                "resource": {
                    "resourceType": "Specimen",
                    "id": "s1",
                    "subject": {"reference": "Patient/p1"},
                    "collection": {"collectedDateTime": "2026-12-10T08:00:00+07:00"},
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "id": "obs1",
                    "subject": {"reference": "Patient/p1"},
                    "effectiveDateTime": "2026-12-10T08:30:00+07:00",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "dr1",
                    "meta": {"profile": ["http://fhir.hl7.org.vn/core/StructureDefinition/VNCoreDiagnosticReportLab"]},
                    "subject": {"reference": "Patient/p1"},
                    "specimen": [{"reference": "Specimen/s1"}],
                    "result": [{"reference": "Observation/obs1"}],
                    "issued": "2026-12-10T09:00:00+07:00",
                }
            },
            {
                "resource": {
                    "resourceType": "Claim",
                    "id": "clm1",
                    "patient": {"reference": "Patient/p1"},
                    "item": [{"net": {"value": 150000}}, {"net": {"value": 50000}}],
                    "total": {"value": 200000},
                }
            },
        ],
    }
    assert mod.validate_fhir_bundle_graph(valid_bundle) == []

    broken_bundle = {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {"resource": {"resourceType": "Patient", "id": "p1"}},
            {"resource": {"resourceType": "Patient", "id": "p2"}},
            {
                "resource": {
                    "resourceType": "Coverage",
                    "id": "cov-bad",
                    "beneficiary": {"reference": "Patient/p1"},
                    "period": {"start": "01/01/2026"},
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "id": "obs-other",
                    "subject": {"reference": "Patient/p2"},
                    "effectiveDateTime": "2026-12-10T10:00:00+07:00",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "dr-bad",
                    "meta": {"profile": ["http://fhir.hl7.org.vn/core/StructureDefinition/VNCoreDiagnosticReport"]},
                    "subject": {"reference": "Patient/p1"},
                    "result": [
                        {"reference": "Observation/obs-other"},
                        {"reference": "Observation/missing-id"},
                    ],
                    "issued": "2026-12-10T09:00:00+07:00",
                }
            },
            {
                "resource": {
                    "resourceType": "Claim",
                    "id": "clm-bad",
                    "patient": {"reference": "Patient/p1"},
                    "item": [{"net": {"value": 100000}}],
                    "total": {"value": 250000},
                }
            },
        ],
    }
    found_ids = {f.rule_id for f in mod.validate_fhir_bundle_graph(broken_bundle)}
    assert {
        "VNCORE_ABSTRACT_PARENT_PROFILE",
        "VN_COVERAGE_PERIOD_FORMAT",
        "FHIR_CROSS_RESOURCE_PATIENT_MISMATCH",
        "FHIR_UNRESOLVED_BUNDLE_REF",
        "FHIR_TEMPORAL_INCONSISTENCY",
        "FHIR_FINANCIAL_IMBALANCE",
    }.issubset(found_ids)


def test_healthcare_interop_mcp_sync_complies_with_profiles(tmp_path: Path) -> None:
    registry = packs_mod.load_registry()
    profiles_data = yaml.safe_load((REPO_ROOT / ".mcp.profiles.yaml").read_text(encoding="utf-8"))
    mcp_path = tmp_path / ".mcp.json"
    mcp_path.write_text('{"mcpServers": {}}\n', encoding="utf-8")

    added, _ = packs_mod.sync_mcp(registry, ["healthcare-interop"], mcp_path)
    assert "langcare-mcp-fhir" in added
    mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
    for prof in ("vn-pdpl-2025", "healthcare-samd-intl"):
        assert validate_mcp_against_profiles(mcp_data, profiles_data, prof) == []
