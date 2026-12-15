---
name: openehr-fhir-dicom-stack
description: >-
  Architect and integrate hospital digital health stacks combining openEHR (EHRbase), HL7 FHIR R4 (Medplum/HAPI), Snowstorm ECL, Orthanc/OHIF DICOMweb, SMART on FHIR, CDS Hooks, and Open Integration Engine. Dùng khi thiết kế kho dữ liệu lâm sàng CDR, kết nối PACS/OHIF, máy chủ thuật ngữ hoặc cổng tích hợp LIS/HIS.
---

# Hospital Interoperability Stack: openEHR + FHIR R4 + DICOMweb + OIE

## When to use

- Designing a Clinical Data Repository (CDR), EMR backend, imaging pipeline, or lab/RIS bridge.
- Choosing between openEHR and FHIR, or integrating PACS/OHIF/Snowstorm/OIE into an AI-ready healthcare platform.

## Architectural layer assignment (No false dichotomy)

1. **Clinical persistence (`openEHR` / `EHRbase`)**:
- Use two-level modeling (stable Reference Model + clinician-governed Archetypes/Templates) for decades-long clinical records without DB schema migrations per new form.
- Rely on built-in `VERSIONED_COMPOSITION` and `CONTRIBUTION` audit trails, AQL clinical queries, and separation of `ehr_id` from patient demographics (privacy by design).

2. **Operational API & app exchange (`HL7 FHIR R4` / `Medplum` or `HAPI FHIR JPA`)**:
- Expose FHIR R4 (production baseline; track R5/R6 ballot without breaking R4 clients) for apps, portals, SMART on FHIR, and national gateways.
- Choose `Medplum` (Apache 2.0, TypeScript/PostgreSQL) for TypeScript product stacks needing built-in auth/Bots; choose `HAPI FHIR JPA` (Apache 2.0, Java) for Java reference-grade self-hosted control.

3. **Terminology sidecar (`Snowstorm`, Apache 2.0)**:
- Delegate SNOMED CT ECL (`$expand` with `filter=<<233604007|Pneumonia|`), IPS Terminology, and ConceptMap lookups to a local `Snowstorm` sidecar instead of relying on limited built-in HAPI terminology features.

4. **Master Patient Index (EMPI)**:
- Store assigning authority, system, type, and value for every MRN.
- Persist deterministic/probabilistic match confidence and immutable `merge` / `unmerge` events with active intervals so warehouse and CDR can cleanly undo source merges.

5. **Hospital feeds & lab analyzers (`Open Integration Engine` - OIE)**:
- Use `Open Integration Engine` (open-source community successor to Mirth Connect) to bridge `ASTM E1381` (`LIS01-A`) / `ASTM E1394` (`LIS2-A2`) lab analyzers and `HL7 v2` (`ADT`, `ORM`, `ORU`) feeds into FHIR R4.

## Imaging and DICOMweb production guardrails

- **Never proxy DICOMweb synchronously onto a legacy DIMSE PACS** (a 32-64 association cap causes 504 timeouts with ~10 concurrent radiologists). Deploy a write-through HTTP edge cache (`Orthanc` or `dcm4chee-arc-light` on NVMe/S3) fed via async DIMSE routing (`MWL`/`MPPS`/`C-STORE`).
- **OHIF Viewer v3.13+ / Cornerstone3D tuning**: cap `maxNumberOfWebWorkers` (max 6), enable `enableStudyLazyLoad: true`, prefer decoupled WADO-RS metadata + HTJ2K frame streaming over full Part 10 downloads, and use `bulkDataURI: { enabled: true, relativeResolution: 'series' }`.
- **DICOMweb 2026a client pitfalls** [CAN-KIEM-CHUNG]:
  - HTTP `202` from `STOW-RS` means partial success, not queued; always inspect `FailedSOPSequence` and `ReferencedSOPSequence`.
  - JSON keys are uppercase hex tags and every attribute value is an array; handle `Value`, `BulkDataURI`, and `InlineBinary` explicitly; accept numeric VRs (`IS`, `DS`, `SV`, `UV`) encoded as strings or numbers.
  - Handle both `204 No Content` and `200 []` for zero-result `QIDO-RS` searches (behavioral change in DICOM 2026a).

## Clinical workflow touchpoints

- **SMART on FHIR (OAuth 2.0 + OIDC + PKCE)**: request minimum scopes (such as `patient/Observation.read`), verify site-granted write scopes explicitly, and handle EHR launch vs standalone launch context cleanly.
- **CDS Hooks 2.0.1** [CAN-KIEM-CHUNG]: return concise actionable cards at `patient-view` or `order-sign` within clinician latency budgets, preserving human sign-off per `docs/rules/12-clinical-ai-safety.md`.

## Local sandbox asset

A localhost-only development sandbox template is bundled at `assets/docker-compose.health-sandbox.yml` (profiles: `fhir`, `openehr`, `imaging`, `terminology`, `oie`). Bind all ports to `127.0.0.1` and never ingest un-deidentified real patient data into dev containers.
