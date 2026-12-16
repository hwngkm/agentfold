---
name: dual-path-dicom-deid
description: >-
  Build and audit dual-path DICOM de-identification pipelines covering PS3.15 Annex E header profiles, burned-in pixel PHI masking, consistent UID remapping, and seeded PHI validation. Dùng khi xuất ảnh DICOM ra khỏi PACS cho nghiên cứu, huấn luyện AI hoặc kiểm toán khử nhận dạng ảnh y khoa.
---

# Dual-Path DICOM De-Identification (Header + Pixel)

## When to use

- Exporting DICOM imaging studies from hospital PACS/Orthanc to research lakes, AI training pipelines, or multi-center validation sets.
- Auditing imaging datasets for compliance with Vietnam PDPL (Law 91/2025/QH15 Article 2 [CAN-KIEM-CHUNG]), HIPAA Safe Harbor, or GDPR anonymization.

## Core rule: Header scrubbing alone is never sufficient

DICOM PS3.15 Annex E [CAN-KIEM-CHUNG] explicitly warns that attribute-level scrubbing does not guarantee an object is de-identified. PHI hides in three surfaces: standard header tags, nested/private vendor blocks, and pixel data (burned-in banners on ultrasound, screenshots, scanned referral forms, and 3D head-scan facial reconstructions).

## Dual-path pipeline design

### Path 1: Metadata and header de-identification

1. Apply DICOM PS3.15 Annex E Basic Application Level Confidentiality Profile plus explicit options matching study endpoints.
2. Remove or pseudonymize direct identifiers (`(0010,0010)` Patient Name, `(0010,0020)` Patient ID, `(0010,0030)` Birth Date, Institution/Referring Physician), while retaining clinically necessary device tags (`(0008,0070)` Manufacturer) when permitted.
3. **UID consistency**: replace `StudyInstanceUID`, `SeriesInstanceUID`, and `SOPInstanceUID` using deterministic, internally consistent mappings (store any controlled re-identification crosswalk in an isolated, access-restricted vault). Never blank UIDs.
4. **Longitudinal dates**: apply a consistent per-patient date shift (preserving study order and intervals) rather than destructive deletion when longitudinal endpoints require timing, subject to legal/IRB approval.
5. **Private attributes**: treat all unknown vendor private tags (especially opaque `OB` binary blocks) as high-risk and strip by default unless explicitly listed in a reviewed safe-private allowlist.
6. Record CID 7050 profile codes in `(0012,0064) De-identification Method Code Sequence`.

### Path 2: Burned-in pixel and overlay cleaning

1. Inspect **every frame** (text position can move across multi-frame ultrasound/cine loops) and inspect DICOM overlay planes separately from pixel data.
2. Run text detection + OCR + semantic NER classification to distinguish PHI (names, MRNs, dates, facility banners) from clinical measurements and anatomical labels that must be preserved.
3. Overwrite the **stored pixel values directly** (black-out mask); never rely on reversible shutters or display overlays.
4. Preserve quantitative pixel fidelity (CT Hounsfield Units, MRI T1/T2 contrast) outside masked regions.
5. Only after **both** Path 1 and Path 2 succeed, set `(0012,0062) Patient Identity Removed = YES` and `(0028,0301) Burned In Annotation = NO`.

## Required validation metrics before dataset release

Validate every pipeline release against a **seeded PHI test corpus** with an answer key and measure:

- Residual PHI findings (weighted by severity: names/IDs highest).
- False-removal findings (clinical measurements or anatomy text erroneously blanked).
- UID consistency defects (broken SOP/Series references or collisions per 1,000 UIDs).
- Date-order and interval preservation rate across multi-study patients.
- Confidence-scored human QA review queue for ambiguous frames across multiple window/level settings.

## Local repo guard alignment

Any DICOM committed or staged in a repository is scanned by `scripts/hooks/phi_egress_guard.py` for `(0012,0062) = YES` and `(0028,0301) = NO`. Keep real or large imaging datasets outside Git using PACS/Orthanc or versioned object storage (DVC/lakeFS).


## Deterministic verification

Run `python packs/healthcare-interop/skills/dual-path-dicom-deid/scripts/check_dicom_deid.py <file.dcm|metadata.json>` to verify PS3.15 flags, `DeidentificationMethod`, and absence of residual identity tags.
