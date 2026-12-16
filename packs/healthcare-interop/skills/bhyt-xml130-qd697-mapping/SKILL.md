---
name: bhyt-xml130-qd697-mapping
description: >-
  Design and audit adapters between hospital HIS/EMR, FHIR R4, BHYT XML1-XML15 submissions, QD 697 12-group cost statements, 34-province 2-tier addresses, and VNeID health book feeds. Dùng khi ánh xạ dữ liệu BHYT, bảng kê chi phí QĐ 697, địa giới 34 tỉnh hoặc SSKĐT VNeID.
---

# BHYT XML1-XML15, QD 697 Cost Statement & VN National Feeds Mapping

## When to use

- Building or maintaining BHYT gateway adapters (`Check-in` + `XML1` through `XML15`).
- Migrating hospital billing output to the 12-group cost statement under QD 697/QD-BYT (19/03/2026, software transition deadline 01/07/2026 [CAN-KIEM-CHUNG]).
- Updating Vietnamese identifiers, administrative addresses, department codes, or VNeID electronic health book exports.

## Architecture separation rule

Keep the clinical core (`hl7.fhir.vn.core.base`) strictly decoupled from insurance submission logic (`hl7.fhir.vn.bhyt.submission`) so frequent BHYT circular updates never break clinical EMR storage:

1. **BHYT inspection and claims axis (`Claim` / `ExplanationOfBenefit`)**:
- Supports 16 logical models: `Check-in` (sent upon first billable cost) + `XML1` (encounter summary), `XML2` (drugs), `XML3` (procedures & supplies), `XML4` (paraclinical results), `XML5` (clinical progress), `XML6` (HIV/AIDS), `XML7` (discharge certificate), `XML8` (EMR summary), `XML9` (birth certificate), `XML10` (maternity rest), `XML11` (social insurance leave), `XML12` (medical assessment), `XML13` (referral), `XML14` (follow-up appointment), `XML15` (TB treatment) [CAN-KIEM-CHUNG].
- Enforce key conditional fields: `LY_DO_VNT` when `MA_LOAI_KCB` in `{3, 4, 9}`; `MA_DICH_VU` vs `MA_VAT_TU` (`MA_NHOM=10`); `MA_GIUONG` for bed groups `{14, 15, 16}`; `NGAY_KQ` outside bed groups `{14, 15, 16}` [CAN-KIEM-CHUNG].

2. **Cost statement axis (`Invoice` + `Composition` - ADR-0021)**:
- Under QD 697/QD-BYT (19/03/2026), map the 12 cost groups (13 columns, multi-BHYT support) to `VNCoreCostStatementInvoice` + `VNCoreCostStatementComposition`, kept separate from `Claim`/`ExplanationOfBenefit` [CAN-KIEM-CHUNG].

## Identifiers, codes, and history preservation

- **CCCD**: exactly 12 digits (`<12-digit-cccd>`). Never store real patient numbers in repo examples.
- **BHYT card**: accept both current 10-digit social/health insurance format and legacy 15-character format; format `Coverage.period` dates strictly as ISO `YYYY-MM-DD`, never `DD/MM/YYYY`.
- **Facility code (CSKCB)**: 5 digits.
- **Administrative address (2-tier 34 provinces per NQ 202/2025/QH15 [CAN-KIEM-CHUNG])**:
  - Store current province (34 units) + ward/commune for new records.
  - Preserve legacy 63-province codes and record dates via history binding; never destructively overwrite historical records to new codes.
- **Departments and clinical codes**:
  - Track 67 shared department codes (`vn-department-cs` per QD 1804/QD-BYT replacing 54 codes in QD 2010/QD-BYT) [CAN-KIEM-CHUNG].
  - Keep code, code system URI, version, and display together for ICD-10 VN (TT 06/2026/TT-BYT + QD 1849/QD-BYT [CAN-KIEM-CHUNG]), SNOMED CT VN (Waves 1-3: QD 2427, 2493, 2805/QD-BYT [CAN-KIEM-CHUNG]), and LOINC.

## VNeID Electronic Health Book (SSKDT) rules

- Reference baseline: QD 1332/QD-BYT (21/05/2024), QD 2733/QD-BYT (17/09/2024), QD 31/QD-BYT (06/01/2026), and QD 3675/QD-BYT (27/11/2026 - do not confuse with the 28/11/2025 cardiology procedure decision sharing the same number).
- Access control invariant: verifying a guardian/representative relationship or linked VNeID account must NOT automatically grant unrestricted access to specially protected clinical information.

## Implementation checklist

- Maintain versioned `ConceptMap` / mapping tables with provenance for every local HIS code to national XML/FHIR code.
- Reconcile totals across `XML1`, `XML2`, `XML3`, and `Invoice` in automated tests before cutover, preserving backward compatibility with active BHYT gateway submissions.

- Run `python packs/healthcare-interop/skills/bhyt-xml130-qd697-mapping/scripts/validate_bhyt_xml.py <claim.xml>` to validate required XML1-XML3 tags, QD 697 `MA_NHOM`, and Invoice separation.
