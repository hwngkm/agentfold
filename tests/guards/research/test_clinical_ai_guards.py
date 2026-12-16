"""Loi kiem thu CI cho goi clinical-ai-ml: VRAM/KV-cache, MEDS, chong ro ri va MCP."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import yaml

from tests.guards.healthcare.test_mcp_profiles import validate_mcp_against_profiles

REPO_ROOT = Path(__file__).resolve().parents[3]
CLINICAL_AI_SKILLS = REPO_ROOT / "packs" / "clinical-ai-ml" / "skills"


def _load_module(mod_name: str, script_path: Path) -> ModuleType:
    assert script_path.is_file(), f"Thieu script: {script_path}"
    spec = importlib.util.spec_from_file_location(mod_name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_vram_kv_cache_math_and_prod_serving_audit() -> None:
    mod = _load_module(
        "estimate_vram_kv",
        CLINICAL_AI_SKILLS / "onprem-clinical-inference-sizing" / "scripts" / "estimate_vram_kv.py",
    )

    kv_fp16 = mod.calculate_kv_cache_gib(64, 8, 128, 32768, 16, "fp16")
    kv_fp8 = mod.calculate_kv_cache_gib(64, 8, 128, 32768, 16, "fp8")
    assert abs(kv_fp16 - 128.0) < 1e-6
    assert abs(kv_fp8 - 64.0) < 1e-6

    fit_1gpu = mod.evaluate_vram_budget(20.5, kv_fp8, gpu_vram_gb=80.0, gpu_count=1)
    fit_2gpu = mod.evaluate_vram_budget(20.5, kv_fp8, gpu_vram_gb=80.0, gpu_count=2)
    assert fit_1gpu.fits is False
    assert fit_2gpu.fits is True

    bad_compose = "services:\n  llm:\n    image: ollama/ollama:latest\n    ports: ['127.0.0.1:11434:11434']\n"
    assert any(
        f.rule_id == "INFER_OLLAMA_IN_PROD"
        for f in mod.audit_inference_config(bad_compose, "docker-compose.prod.yml", production=True)
    )
    assert (
        mod.audit_inference_config(
            "# infer-guard: single-user-dev\n" + bad_compose,
            "docker-compose.dev.yml",
            production=True,
        )
        == []
    )

    good_sglang = (
        "python3 -m sglang.launch_server --model baichuan-inc/Baichuan-M2-32B "
        "--context-length 32768 --kv-cache-dtype fp8_e5m2 --mem-fraction-static 0.88\n"
    )
    assert mod.audit_inference_config(good_sglang, "serve.sh", production=True) == []

    warn_vllm = "vllm serve my-model --max-model-len 32768\n"
    warn_ids = {f.rule_id for f in mod.audit_inference_config(warn_vllm, "serve.sh", production=True)}
    assert {"INFER_VLLM_NO_PREFIX_CACHE", "INFER_LONG_CTX_NO_FP8_KV"}.issubset(warn_ids)


def test_meds_structural_and_split_invariants() -> None:
    mod = _load_module(
        "validate_meds_dataset",
        CLINICAL_AI_SKILLS / "fhir-to-omop-meds-etl" / "scripts" / "validate_meds_dataset.py",
    )

    good_meta = {
        "dataset_name": "synthetic-vn-ehr",
        "dataset_version": "0.1.0",
        "etl_name": "fhir-to-meds",
        "etl_version": "1.0.0",
        "meds_version": "0.3.3",
        "created_at": "2026-12-15T10:00:00+07:00",
    }
    assert mod.validate_dataset_metadata(good_meta) == []
    assert any(
        f.rule_id == "MEDS_METADATA_INVALID_TIMESTAMP"
        for f in mod.validate_dataset_metadata({**good_meta, "created_at": "15/12/2026"})
    )

    good_splits = [
        {"subject_id": 1, "split": "train"},
        {"subject_id": 2, "split": "tuning"},
        {"subject_id": 3, "split": "held_out"},
    ]
    assert mod.validate_subject_splits(good_splits) == []
    bad_splits = good_splits + [{"subject_id": 1, "split": "held_out"}]
    assert any(f.rule_id == "MEDS_SPLIT_SUBJECT_OVERLAP" for f in mod.validate_subject_splits(bad_splits))

    known_codes = {"GENDER//F", "ICD10//I10", "LOINC//2160-0"}
    good_shards = {
        "train/0.json": [
            {"subject_id": 1, "time": None, "code": "GENDER//F"},
            {"subject_id": 1, "time": "2026-01-10T08:00:00Z", "code": "ICD10//I10"},
            {"subject_id": 1, "time": "2026-01-10T09:00:00Z", "code": "LOINC//2160-0"},
        ],
        "held_out/0.json": [
            {"subject_id": 3, "time": "2026-02-01T10:00:00Z", "code": "ICD10//I10"},
        ],
    }
    assert mod.validate_meds_shards(good_shards, known_codes=known_codes) == []

    bad_shards = {
        "train/0.json": [
            {"subject_id": 1, "time": "2026-01-10T09:00:00Z", "code": "ICD10//I10"},
            {"subject_id": 1, "time": "2026-01-10T08:00:00Z", "code": "UNKNOWN//999"},
            {"subject_id": 2, "time": "2026-01-11T08:00:00Z", "code": "ICD10//I10"},
            {"subject_id": 1, "time": "2026-01-12T08:00:00Z", "code": "ICD10//I10"},
        ],
        "train/1.json": [
            {"subject_id": 2, "time": "2026-01-12T08:00:00Z", "code": "ICD10//I10"},
        ],
    }
    found_ids = {f.rule_id for f in mod.validate_meds_shards(bad_shards, known_codes=known_codes)}
    assert {
        "MEDS_SUBJECT_SPLIT_ACROSS_SHARDS",
        "MEDS_SUBJECT_NOT_CONTIGUOUS",
        "MEDS_EVENTS_NOT_TIME_SORTED",
        "MEDS_UNKNOWN_CODE",
    }.issubset(found_ids)


def test_research_anti_leakage_manifest_r_and_claim_guards() -> None:
    mod = _load_module(
        "check_research_repro",
        CLINICAL_AI_SKILLS / "clinical-research-repro-guards" / "scripts" / "check_research_repro.py",
    )

    clean_splits = [
        {"patient_id": "P001", "site_id": "HOSP_A", "split": "train"},
        {"patient_id": "P002", "site_id": "HOSP_A", "split": "val"},
        {"patient_id": "P003", "site_id": "HOSP_B", "split": "external_test"},
    ]
    assert mod.check_patient_split_leakage(clean_splits, site_col="site_id") == []

    leaky_splits = clean_splits + [{"patient_id": "P001", "site_id": "HOSP_A", "split": "external_test"}]
    leak_ids = {f.rule_id for f in mod.check_patient_split_leakage(leaky_splits, site_col="site_id")}
    assert {"RESEARCH_PATIENT_SPLIT_LEAKAGE", "RESEARCH_SITE_LEAKAGE_EXTERNAL"}.issubset(leak_ids)

    good_manifest = {
        "git_sha": "3f4beb1",
        "dataset_hash": "lakefs://ehr-meds/a1b2c3d4",
        "config_snapshot_hash": "sha256:abcdef123456",
        "seeds": [42, 43, 44],
        "split_level": "patient",
        "reporting_guideline": "TRIPOD+AI",
        "metrics": {
            "discrimination": {"metric": "AUROC", "value": 0.86, "ci_low": 0.83, "ci_high": 0.89},
            "calibration": {"calibration_slope": 0.98, "brier_score": 0.09},
        },
        "subgroups": [{"stratum": "age>=65", "n": 420, "discrimination": 0.84}],
    }
    assert mod.validate_repro_manifest(good_manifest) == []

    bad_manifest = {
        "git_sha": "not-hex",
        "split_level": "slice",
        "reporting_guideline": "TRIPOD-LLM",
        "metrics": {
            "discrimination": {"metric": "AUROC", "value": 0.91},
            "calibration": {"hosmer_lemeshow_p": 0.42},
        },
        "subgroups": [],
    }
    bad_ids = {f.rule_id for f in mod.validate_repro_manifest(bad_manifest)}
    assert {
        "REPRO_INVALID_GIT_SHA",
        "RESEARCH_NON_PATIENT_SPLIT_LEVEL",
        "REPRO_MISSING_CONFIDENCE_INTERVAL",
        "REPRO_INCOMPLETE_CALIBRATION",
        "RESEARCH_AVOID_HOSMER_LEMESHOW",
        "REPRO_MISSING_SUBGROUPS",
        "TRIPOD_LLM_MISSING_METADATA",
    }.issubset(bad_ids)

    bad_r = "x <- rnorm(100)\nwrite.csv(x, 'data/raw/patients.csv')\n"
    r_ids = {f.rule_id for f in mod.audit_r_repro_script(bad_r, "R/01_prep.R")}
    assert {"R_MUTATES_RAW_DATA", "R_RANDOM_WITHOUT_SEED"}.issubset(r_ids)

    good_r = "set.seed(42)\nx <- rnorm(100)\nwrite.csv(x, 'data/processed/clean.csv')\n"
    assert mod.audit_r_repro_script(good_r, "R/01_prep.R") == []

    claim_draft = "We evaluated against ground truth using external validation.\n"
    claim_ids = {f.rule_id for f in mod.audit_reporting_terminology(claim_draft, "paper.md", "CLAIM-2024")}
    assert {"CLAIM2024_USE_REFERENCE_STANDARD", "CLAIM2024_USE_EXTERNAL_TESTING"}.issubset(claim_ids)


def test_clinical_ai_pack_mcp_integration_complies_with_strict_profiles() -> None:
    registry = yaml.safe_load((REPO_ROOT / "packs" / "registry.yaml").read_text(encoding="utf-8"))
    profiles = yaml.safe_load((REPO_ROOT / ".mcp.profiles.yaml").read_text(encoding="utf-8"))

    pack = registry["packs"]["clinical-ai-ml"]
    assert pack["status"] == "ready"

    mcp_servers = {item["name"]: item["config"] for item in pack.get("integrations", []) if item.get("kind") == "mcp"}
    assert "medcalc-python-sandbox" in mcp_servers

    mcp_payload = {"mcpServers": mcp_servers}
    for prof in ("vn-pdpl-2025", "healthcare-samd-intl"):
        assert validate_mcp_against_profiles(mcp_payload, profiles, prof) == []


def test_monai_map_manifest_validator() -> None:
    mod = _load_module(
        "validate_map_manifest",
        CLINICAL_AI_SKILLS / "monai-deploy-map-pipeline" / "scripts" / "validate_map_manifest.py",
    )
    manifest_path = CLINICAL_AI_SKILLS / "monai-deploy-map-pipeline" / "assets" / "map_manifest.yaml"
    assert mod.validate_map_manifest_file(manifest_path) == []

    bad = {
        "api_version": "1.0",
        "model_info": {"uid": "bad-uid"},
        "clinical_safety": {"require_radiologist_signoff": False},
    }
    issues = mod.validate_map_manifest_data(bad)
    assert any("MAP_MISSING_APPLICATION" in i for i in issues)
    assert any("MAP_MODEL_INVALID_UID" in i for i in issues)
    assert any("MAP_SAFETY_SIGNOFF_REQUIRED" in i for i in issues)
