---
name: fhir-to-omop-meds-etl
description: >-
  Design and validate ETL pipelines from de-identified FHIR/EHR data to OMOP CDM v5.4 (OHDSI DQD) and MEDS Parquet for EHR foundation models. Dùng khi thiết kế hoặc kiểm thử đường ống ETL từ FHIR/EHR đã khử nhận dạng sang OMOP CDM v5.4 (OHDSI DQD) và chuẩn MEDS Parquet.
---

# De-Identified FHIR to OMOP CDM v5.4 & MEDS ETL

## When to use

- Building an observational research data warehouse (OMOP CDM v5.4) from a FHIR operational store.
- Preparing longitudinal coded EHR event streams in Medical Event Data Standard (MEDS) Parquet format for foundation models (such as CLMBR-T-base, MOTOR, or EHRMamba) and few-shot benchmarks (EHRSHOT).
- Auditing ETL outputs for lineage, subject-shard integrity, and train/test leakage before training.

## Mandatory de-identification gate before ETL

Never run research or ML ETL directly against identifiable operational FHIR stores. All upstream records must first pass through the de-identification firewall (`docs/rules/11-healthcare-phi-pdpl.md`) and EMPI merge/unmerge reconciliation so longitudinal timelines remain intact without leaking PHI.

## Dual target outputs

1. **Observational analytics (`OMOP CDM v5.4`)**:
- Preserve 4-dimensional data lineage from every OMOP row back to source system, FHIR resource ID/version, mapping version, and survivorship rule.
- Retain unmapped local codes explicitly flagged as unmapped rather than silently dropping clinical facts.
- Validate every warehouse build with **OHDSI Data Quality Dashboard (DQD)** and **Achilles** before exposing cohorts in **ATLAS**.

2. **Longitudinal ML timelines (`MEDS` - Medical Event Data Standard)**:
- Core event `DataSchema` columns: `subject_id` (int64, required, non-null), `time` (timestamp[us], required, nullable only for static demographics), `code` (string, required, non-null), plus optional `numeric_value` (float32) and `text_value` (large_string).
- Required metadata artifacts under `$MEDS_ROOT/metadata/`:
  - `dataset.json` (`dataset_name`, `dataset_version`, `etl_name`, `etl_version`, `meds_version`, `created_at` ISO-8601).
  - `codes.parquet` (`code`, `description`, `parent_codes`, optional UCUM `unit`).
  - `subject_splits.parquet` (`subject_id`, `split` in `train`, `tuning`, `held_out`).
- **Hard MEDS structural invariants**:
  - A single `subject_id` MUST live in one and only one Parquet shard (never split across shards).
  - All rows for a `subject_id` MUST be contiguous within its shard and sorted non-decreasing by `time` (static `null` timestamps placed before dynamic events).
  - Zero `subject_id` overlap across `train`, `tuning`, and `held_out`.
- Version bronze/silver/gold snapshots using zero-copy branching (`lakeFS` / `DVC`) tied to Git commit SHA and MLflow run ID.

## Deterministic MEDS validation script

Validate metadata, split disjointness, shard integrity, temporal ordering, and code coverage:

```sh
python packs/clinical-ai-ml/skills/fhir-to-omop-meds-etl/scripts/validate_meds_dataset.py \
  --metadata path/to/metadata/dataset.json \
  --splits path/to/metadata/subject_splits.csv \
  --codes path/to/metadata/codes.csv \
  --shards-dir path/to/data_json_or_csv_shards/
```
