---
name: clinical-research-repro-guards
description: >-
  Audit biomedical AI studies for patient-level split anti-leakage, reproducibility manifests, R targets/Quarto pipelines, and international reporting checklists. Dùng khi thiết kế nghiên cứu AI y sinh, kiểm tra chống rò rỉ dữ liệu theo cấp bệnh nhân, xác minh manifest tái lập, chạy pipeline R targets/Quarto hoặc đối chiếu bảng kiểm TRIPOD+AI, TRIPOD-LLM, CLAIM 2024 và FUTURE-AI.
---

# Clinical AI Research Anti-Leakage, Reproducibility & Reporting Guards

## When to use

- Setting up an AI research or clinical validation repository (Python PyTorch/Hydra/MLflow or R `{targets}`/`{renv}`/Quarto).
- Auditing dataset splits, evaluation metrics, fairness subgroups, and manuscript compliance before submission or clinical pilot.

## Stage-matched international reporting guidelines [CAN-KIEM-CHUNG]

1. **Problem formulation (before coding)**: `RIVU-AI` (verify consequential unmet need, meaningful uncertainty, and feasible clinical action).
2. **Whole lifecycle governance**: `FUTURE-AI` (6 principles: Fairness, Universality, Traceability, Usability, Robustness, Explainability; 30 recommendations).
3. **Model development & validation**:
- Prediction models (ML or regression): `TRIPOD+AI` (27 main items / 52 sub-items + 13 abstract items; supersedes TRIPOD 2015).
- Clinical LLMs: `TRIPOD-LLM` (19 main items / 50 sub-items; must log exact model version, closed-API inference date, seed, temperature, max_tokens, compute, and human alignment).
- Medical imaging AI: `CLAIM 2024 Update` (44 items; use `reference standard` instead of `ground truth`, use `external testing` instead of `external validation`, document image acquisition protocol in Item 13).
- Diagnostic test accuracy: `STARD-AI` (40 items).
4. **Live clinical evaluation & trials**: `DECIDE-AI` (early-stage live human-factors and safety evaluation) followed by `SPIRIT-AI` (trial protocol) and `CONSORT-AI` (RCT reporting).

## Non-negotiable scientific invariants

- **Strict patient/site-level splitting**: Split by `patient_id` / `subject_id` (and by `site_id` or calendar period for external testing). Fit every imputer, scaler, feature selector, and hyperparameter search strictly inside training folds only.
- **Complete performance reporting**: Never report AUROC alone. Report discrimination with 95% confidence intervals (bootstrap >= 500 or DeLong), calibration (calibration slope, smoothed calibration curve, Brier/ECE; avoid relying solely on Hosmer-Lemeshow), clinical net benefit (Decision Curve Analysis), and pre-specified subgroup performance to expose hidden stratification.
- **Reproducible experiment manifest**: Every reported run must emit `repro_manifest.json` matching `assets/repro_manifest.schema.json` (`git_sha`, `dataset_hash`, `config_snapshot_hash`, `seeds`, metrics, subgroups, and guideline tag).
- **R biostatistics reproducibility**: Orchestrate DAG steps with `{targets}` (`_targets.R`), lock package versions with `{renv}` (`renv.lock`), render manuscripts via `tarchetypes::tar_quarto()` (zero manual copy-paste), lint with `{lintr}`, keep `data/raw/` strictly read-only, and call `set.seed()` immediately before every stochastic step.

## Deterministic research audit script

```sh
python packs/clinical-ai-ml/skills/clinical-research-repro-guards/scripts/check_research_repro.py \
  --splits path/to/splits.csv \
  --manifest path/to/repro_manifest.json \
  --r-script path/to/analysis.R \
  --manuscript path/to/draft.md --guideline CLAIM-2024
```
