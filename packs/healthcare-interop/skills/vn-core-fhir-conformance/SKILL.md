---
name: vn-core-fhir-conformance
description: >-
  Pin and validate HL7 FHIR R4 resources against VN Core FHIR IG v0.10.0 in CI, preventing the 2024 SemVer 1.0.0 resolution trap and closing cross-resource validation blind spots. Dùng khi thiết lập kiểm định FHIR R4 cho HIS, EMR, EHR, HIE Việt Nam, ghim gói .tgz cục bộ hoặc kiểm tra đồ thị liên tài nguyên trong CI.
---

# VN Core FHIR IG v0.10.0 Conformance

## When to use

- Setting up FHIR R4 validation in CI for Vietnamese HIS, EMR, EHR, or HIE projects.
- Pinning VN Core IG packages in `sushi-config.yaml`, HAPI FHIR/Medplum package caches, or `validator_cli.jar`.
- Auditing why payloads with 0 `$validate` errors still fail clinical or BHYT reconciliation.

## Mandatory package pinning rules (Critical SemVer trap)

VN Core FHIR IG v0.10.0 (`http://fhir.hl7.org.vn/core`, CC-BY-4.0, draft for community review) [CAN-KIEM-CHUNG] shares package ID `hl7.fhir.vn.core` with an older 2024 package (`1.0.0`, canonical `http://fhir.ehealth.gov.vn/core/`, only 8 profiles).

1. Never use `latest` or omit the version: under SemVer, `1.0.0 > 0.10.0`, so resolvers silently pull the obsolete 2024 package.
2. Never pass `-ig hl7.fhir.vn.core#0.10.0` expecting registry download before v0.10.0 is mirrored on `packages.fhir.org`. Download the `.tgz` artifacts locally and point `validator_cli.jar` directly to the local `.tgz` file path.
3. Record the SHA-256 checksum of every downloaded `.tgz` in a repo lockfile (`vncore-packages.lock.json`) and verify checksums in CI.
4. Install only the modular packages in scope (9 packages total: 8 modular + 1 combined `hl7.fhir.vn.core`):
- `hl7.fhir.vn.core.base` (core demographics, encounters, clinical records)
- `hl7.fhir.vn.bhyt.submission` (16 BHYT logical models + StructureMaps; depends on `core.base`)
- `hl7.fhir.vn.pharmacy` (e-prescription; depends on `core.base`)
- `hl7.fhir.vn.patient-access` (VNeID health book & checkups; depends on `core.base` + `pharmacy`)
- `hl7.fhir.vn.legal` (machine-readable legal registry `VNLegalDocumentRefCS`)
- `hl7.fhir.vn.terminology.clinical` and `hl7.fhir.vn.terminology.traditional-medicine`
- `hl7.fhir.vn.device` (medical device profiles and UDI)

## Six-step validation workflow

1. Install scoped local `.tgz` packages verified by SHA-256.
2. Run FHIR `$validate` / `validator_cli.jar`: require 0 errors on Tier 1 FHIRPath invariants (such as `vn-cccd-format` 12 digits and conditional BHYT XML required fields).
3. Separate errors from warnings: formula invariants (such as `bhyt-xml1-bhtt-formula` or `bhyt-xml1-so-ngay-dtri-formula`) are data-quality warnings, not automatic legal rejection grounds without explicit business basis.
4. Author against domain child profiles (for example `VNCoreDiagnosticReportLab`), never directly against abstract parent profiles like `VNCoreDiagnosticReport`.
5. Run the secondary cross-resource graph and financial validator (`scripts/validate_vncore_ci.py`) to close single-resource FHIRPath blind spots:
- Cross-resource `Patient` reference mismatch between linked resources.
- Temporal inversions (for example `DiagnosticReport.issued` before `Specimen.collection.collectedDateTime`).
- Unresolved internal `Bundle` references.
- LOINC domain metadata (`CLASSTYPE`, `ORDER_OBS`) and `UnitsRequired=Y` UCUM units.
- `vn-cls-cs` appendix alignment against `category`.
- Cross-resource financial balance (`Claim` vs `ClaimResponse` vs `ExplanationOfBenefit`).
6. Test role-specific `CapabilityStatement` search parameters, `_include`/`_revinclude`, and `$summary` (IPS) before pilot sign-off.

## Deterministic verification script

Run the bundled pure-Python verifier before merging FHIR changes:

```sh
python packs/healthcare-interop/skills/vn-core-fhir-conformance/scripts/validate_vncore_ci.py \
  --check-config path/to/config_or_ci.yml \
  --bundle path/to/sample-bundle.json
```

If local `.tgz` files and `validator_cli.jar` are available, also pass `--lockfile vncore-packages.lock.json --tgz-dir ./vendor/vncore --run-java --validator-jar ./vendor/validator_cli.jar`.

## Safety and legal boundary

- VN Core IG is a community draft; Vietnamese statutory regulations always take precedence on conflict.
- Never place real patient CCCD, BHYT card numbers, or live clinical payloads in test fixtures; use symbolic placeholders or synthetic fixtures approved under `docs/rules/11-healthcare-phi-pdpl.md`.
