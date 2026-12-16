#!/usr/bin/env python3
"""Biomedical AI Research Anti-Leakage, Reproducibility & Reporting Guard (pure-stdlib).

Kiem tra 4 truc chat che cho nghien cuu AI y sinh:
1. Chong ro ri du lieu cap benh nhan (`patient_id`/`subject_id`) va cap benh vien (`site_id`)
   giua cac tap train/val/test/external_test.
2. Kiem dinh `repro_manifest.json` (git_sha, dataset_hash, config_snapshot_hash, seeds,
   split_level, discrimination kem 95% CI, calibration, subgroups va llm_metadata neu TRIPOD-LLM).
3. Kiem toan tap lenh thong ke R (cam ghi de `data/raw/`, canh bao thieu `set.seed()`).
4. Kiem tra thuat ngu CLAIM 2024 (`reference standard` thay `ground truth`, `external testing`
   thay `external validation`) [CAN-KIEM-CHUNG].
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VALID_SPLIT_LEVELS = frozenset({"patient", "subject", "site"})
VALID_GUIDELINES = frozenset(
    {
        "TRIPOD+AI",
        "TRIPOD-LLM",
        "CLAIM-2024",
        "STARD-AI",
        "DECIDE-AI",
        "CONSORT-AI",
        "FUTURE-AI",
    }
)

R_RAW_WRITE_RE = re.compile(
    r"(?i)(?:write\.csv|write_csv|write_tsv|write_parquet|saveRDS|save|unlink|file\.remove)\s*\([^)]*data/raw"
)
R_STOCHASTIC_RE = re.compile(r"\b(?:sample|rnorm|runif|rbinom|rgamma|boot|createDataPartition|initial_split)\s*\(")
R_SEED_RE = re.compile(r"\bset\.seed\s*\(")

CLAIM_GROUND_TRUTH_RE = re.compile(r"(?i)\b(?:ground\s+truth|gold\s+standard)\b")
CLAIM_EXT_VAL_RE = re.compile(r"(?i)\bexternal\s+validation\b")


@dataclass(frozen=True)
class ReproFinding:
    severity: str  # "ERROR" | "WARNING"
    rule_id: str
    location: str
    message: str

    def format_line(self) -> str:
        return f"[{self.severity}][{self.rule_id}] {self.location} - {self.message}"


def check_patient_split_leakage(
    rows: Sequence[Mapping[str, Any]],
    entity_col: str = "patient_id",
    split_col: str = "split",
    site_col: str | None = None,
) -> list[ReproFinding]:
    """Xac minh giao tap patient_id (va site_id cho external_test) giua cac split luon rong."""
    findings: list[ReproFinding] = []
    by_split: dict[str, set[str]] = {}
    sites_by_split: dict[str, set[str]] = {}

    for idx, row in enumerate(rows):
        entity = row.get(entity_col)
        split_val = row.get(split_col)
        if entity is None or str(entity).strip() == "":
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="RESEARCH_MISSING_ENTITY_ID",
                    location=f"splits[{idx}]",
                    message=f"Thieu cot dinh danh doi tuong `{entity_col}`.",
                )
            )
            continue
        if not isinstance(split_val, str) or not split_val.strip():
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="RESEARCH_MISSING_SPLIT",
                    location=f"splits[{idx}]",
                    message=f"Thieu cot phan tap `{split_col}`.",
                )
            )
            continue

        sp = split_val.strip().lower()
        by_split.setdefault(sp, set()).add(str(entity).strip())

        if site_col:
            site_val = row.get(site_col)
            if site_val is not None and str(site_val).strip():
                sites_by_split.setdefault(sp, set()).add(str(site_val).strip())

    split_names = sorted(by_split.keys())
    for i, s1 in enumerate(split_names):
        for s2 in split_names[i + 1 :]:
            overlap = sorted(by_split[s1] & by_split[s2])
            if overlap:
                sample = ", ".join(overlap[:5])
                findings.append(
                    ReproFinding(
                        severity="ERROR",
                        rule_id="RESEARCH_PATIENT_SPLIT_LEAKAGE",
                        location=f"{s1}<->{s2}",
                        message=(
                            f"Ro ri cap doi tuong ({entity_col}): {len(overlap)} doi tuong "
                            f"xuat hien o ca '{s1}' va '{s2}' (vi du: {sample})."
                        ),
                    )
                )

    if site_col and "train" in sites_by_split and "external_test" in sites_by_split:
        site_overlap = sorted(sites_by_split["train"] & sites_by_split["external_test"])
        if site_overlap:
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="RESEARCH_SITE_LEAKAGE_EXTERNAL",
                    location="train<->external_test",
                    message=(f"Ro ri co so ({site_col}) vao tap external_test: {', '.join(site_overlap)}."),
                )
            )

    return findings


def validate_repro_manifest(manifest: Mapping[str, Any]) -> list[ReproFinding]:
    """Kiem dinh repro_manifest.json theo yeu cau tai lap va TRIPOD+AI / TRIPOD-LLM."""
    findings: list[ReproFinding] = []

    git_sha = manifest.get("git_sha")
    if not isinstance(git_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", git_sha.strip()):
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="REPRO_INVALID_GIT_SHA",
                location="repro_manifest.git_sha",
                message="`git_sha` phai la chuoi hex 7-40 ky tu.",
            )
        )

    for key in ("dataset_hash", "config_snapshot_hash"):
        val = manifest.get(key)
        if not isinstance(val, str) or not val.strip():
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="REPRO_MISSING_PROVENANCE",
                    location=f"repro_manifest.{key}",
                    message=f"Thieu truong truy vet bat buoc `{key}`.",
                )
            )

    seeds = manifest.get("seeds")
    if (
        not isinstance(seeds, list)
        or not seeds
        or not all(isinstance(s, int) and not isinstance(s, bool) for s in seeds)
    ):
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="REPRO_MISSING_SEEDS",
                location="repro_manifest.seeds",
                message="`seeds` phai la danh sach so nguyen khong rong.",
            )
        )

    split_level = str(manifest.get("split_level", "")).strip().lower()
    if split_level not in VALID_SPLIT_LEVELS:
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="RESEARCH_NON_PATIENT_SPLIT_LEVEL",
                location="repro_manifest.split_level",
                message=(
                    f"`split_level`='{split_level}' khong hop le; bat buoc la mot trong {sorted(VALID_SPLIT_LEVELS)}."
                ),
            )
        )

    guideline = str(manifest.get("reporting_guideline", "")).strip()
    if guideline not in VALID_GUIDELINES:
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="REPRO_INVALID_GUIDELINE",
                location="repro_manifest.reporting_guideline",
                message=f"`reporting_guideline` phai thuoc {sorted(VALID_GUIDELINES)}.",
            )
        )

    metrics = manifest.get("metrics")
    if not isinstance(metrics, Mapping):
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="REPRO_MISSING_METRICS",
                location="repro_manifest.metrics",
                message="Thieu khoi `metrics` gom `discrimination` va `calibration`.",
            )
        )
    else:
        disc = metrics.get("discrimination")
        if not isinstance(disc, Mapping):
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="REPRO_MISSING_DISCRIMINATION",
                    location="repro_manifest.metrics.discrimination",
                    message="Thieu ket qua phan biet (`discrimination`).",
                )
            )
        else:
            val = disc.get("value")
            lo = disc.get("ci_low")
            hi = disc.get("ci_high")
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (val, lo, hi)):
                findings.append(
                    ReproFinding(
                        severity="ERROR",
                        rule_id="REPRO_MISSING_CONFIDENCE_INTERVAL",
                        location="repro_manifest.metrics.discrimination",
                        message="Thieu gia tri hoac khoang tin cay 95% (`value`, `ci_low`, `ci_high`).",
                    )
                )
            elif not (float(lo) <= float(val) <= float(hi)):
                findings.append(
                    ReproFinding(
                        severity="ERROR",
                        rule_id="REPRO_INVALID_CONFIDENCE_INTERVAL",
                        location="repro_manifest.metrics.discrimination",
                        message="Khoang tin cay khong hop le (phai thoa `ci_low <= value <= ci_high`).",
                    )
                )

        cal = metrics.get("calibration")
        if not isinstance(cal, Mapping):
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="REPRO_MISSING_CALIBRATION",
                    location="repro_manifest.metrics.calibration",
                    message="Bat buoc bao cao hieu chuan (`calibration`), khong chi bao cao AUROC.",
                )
            )
        else:
            accepted_cal = any(
                cal.get(k) is not None for k in ("calibration_slope", "brier_score", "ece", "calibration_plot_path")
            )
            if not accepted_cal:
                findings.append(
                    ReproFinding(
                        severity="ERROR",
                        rule_id="REPRO_INCOMPLETE_CALIBRATION",
                        location="repro_manifest.metrics.calibration",
                        message=(
                            "Thieu chi so hieu chuan hop le (`calibration_slope`, `brier_score`, "
                            "`ece` hoac `calibration_plot_path`)."
                        ),
                    )
                )
            if cal.get("hosmer_lemeshow_p") is not None and cal.get("calibration_slope") is None:
                findings.append(
                    ReproFinding(
                        severity="WARNING",
                        rule_id="RESEARCH_AVOID_HOSMER_LEMESHOW",
                        location="repro_manifest.metrics.calibration",
                        message=(
                            "TRIPOD+AI khuyen nghi dung duong cong hieu chuan va calibration slope "
                            "thay cho Hosmer-Lemeshow."
                        ),
                    )
                )

    subgroups = manifest.get("subgroups")
    if not isinstance(subgroups, list) or not subgroups:
        findings.append(
            ReproFinding(
                severity="ERROR",
                rule_id="REPRO_MISSING_SUBGROUPS",
                location="repro_manifest.subgroups",
                message="Thieu danh gia phan nhom xac dinh truoc (`subgroups`) de chong hidden stratification.",
            )
        )

    if guideline == "TRIPOD-LLM":
        llm_meta = manifest.get("llm_metadata")
        required_llm = ("model_name", "model_version", "inference_date", "temperature", "max_tokens")
        if not isinstance(llm_meta, Mapping) or any(llm_meta.get(k) is None for k in required_llm):
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="TRIPOD_LLM_MISSING_METADATA",
                    location="repro_manifest.llm_metadata",
                    message=f"TRIPOD-LLM yeu cau du truong trong `llm_metadata`: {', '.join(required_llm)}.",
                )
            )

    return findings


def audit_r_repro_script(text: str, path_hint: str = "<script.R>") -> list[ReproFinding]:
    """Kiem toan script R sinh thong ke (bao toan data/raw va set.seed)."""
    findings: list[ReproFinding] = []
    if not text:
        return findings

    for line_no, line in enumerate(text.splitlines(), start=1):
        if R_RAW_WRITE_RE.search(line):
            findings.append(
                ReproFinding(
                    severity="ERROR",
                    rule_id="R_MUTATES_RAW_DATA",
                    location=f"{path_hint}:{line_no}",
                    message="Cam ghi de hoac xoa du lieu trong `data/raw/`; hay xuat ra `data/processed/`.",
                )
            )

    if R_STOCHASTIC_RE.search(text) and not R_SEED_RE.search(text):
        findings.append(
            ReproFinding(
                severity="WARNING",
                rule_id="R_RANDOM_WITHOUT_SEED",
                location=path_hint,
                message="Script R co ham ngau nhien nhung khong goi `set.seed()` cuc bo.",
            )
        )

    return findings


def audit_reporting_terminology(
    text: str,
    path_hint: str = "<manuscript>",
    guideline: str = "CLAIM-2024",
) -> list[ReproFinding]:
    """Kiem tra thuat ngu theo CLAIM 2024 Update [CAN-KIEM-CHUNG]."""
    if guideline != "CLAIM-2024" or not text:
        return []
    findings: list[ReproFinding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if CLAIM_GROUND_TRUTH_RE.search(line):
            findings.append(
                ReproFinding(
                    severity="WARNING",
                    rule_id="CLAIM2024_USE_REFERENCE_STANDARD",
                    location=f"{path_hint}:{line_no}",
                    message="CLAIM 2024 khuyen nghi dung `reference standard` thay cho `ground truth` / `gold standard`.",
                )
            )
        if CLAIM_EXT_VAL_RE.search(line):
            findings.append(
                ReproFinding(
                    severity="WARNING",
                    rule_id="CLAIM2024_USE_EXTERNAL_TESTING",
                    location=f"{path_hint}:{line_no}",
                    message="CLAIM 2024 khuyen nghi dung `external testing` thay cho `external validation`.",
                )
            )
    return findings


def _load_split_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8", newline="") as fh:
            return [dict(r) for r in csv.DictReader(fh)]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    raise ValueError(f"Tep splits {path} phai la CSV hoac mang JSON.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clinical AI Research Reproducibility Guard")
    parser.add_argument("--splits", default=None, help="Tep splits CSV/JSON.")
    parser.add_argument("--entity-col", default="patient_id")
    parser.add_argument("--site-col", default=None)
    parser.add_argument("--manifest", default=None, help="Tep repro_manifest.json.")
    parser.add_argument("--r-script", action="append", default=[])
    parser.add_argument("--manuscript", action="append", default=[])
    parser.add_argument("--guideline", default="CLAIM-2024")
    args = parser.parse_args(argv)

    findings: list[ReproFinding] = []
    if args.splits:
        findings.extend(
            check_patient_split_leakage(
                _load_split_rows(Path(args.splits)),
                entity_col=args.entity_col,
                site_col=args.site_col,
            )
        )
    if args.manifest:
        findings.extend(validate_repro_manifest(json.loads(Path(args.manifest).read_text(encoding="utf-8"))))
    for r_file in args.r_script:
        p = Path(r_file)
        findings.extend(audit_r_repro_script(p.read_text(encoding="utf-8"), path_hint=p.as_posix()))
    for doc in args.manuscript:
        p = Path(doc)
        findings.extend(
            audit_reporting_terminology(p.read_text(encoding="utf-8"), path_hint=p.as_posix(), guideline=args.guideline)
        )

    for item in findings:
        sys.stderr.write(item.format_line() + "\n")

    return 1 if any(f.severity == "ERROR" for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
