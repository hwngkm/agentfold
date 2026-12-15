#!/usr/bin/env python3
"""Medical Event Data Standard (MEDS) Structural & Anti-Leakage Validator (pure-stdlib).

Kiem tra cac bat bien cot loi cua MEDS tren metadata JSON va cac shard dang JSON/NDJSON/CSV
(cho phep chay ngoai tuyen trong CI ma khong can cai PyArrow/Polars):
1. metadata/dataset.json day du truong bat buoc va created_at ISO-8601.
2. subject_splits: moi subject_id chi thuoc dung 1 split (khong chong lan train/tuning/held_out).
3. Shard integrity: mot subject_id khong duoc tach ra tren nhieu tep shard.
4. Contiguity & time ordering: du lieu cua mot subject_id phai lien ke nhau trong shard va
   duoc sap xep khong giam theo time (cac ban ghi tinh time=None nam truoc ban ghi co time).
5. Code vocabulary coverage: moi code xuat hien trong su kien phai ton tai trong metadata/codes.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

REQUIRED_DATASET_METADATA_KEYS = (
    "dataset_name",
    "dataset_version",
    "etl_name",
    "etl_version",
    "meds_version",
    "created_at",
)

CANONICAL_MEDS_SPLITS = frozenset({"train", "tuning", "held_out"})


@dataclass(frozen=True)
class MedsFinding:
    severity: str  # "ERROR" | "WARNING"
    rule_id: str
    location: str
    message: str

    def format_line(self) -> str:
        return f"[{self.severity}][{self.rule_id}] {self.location} - {self.message}"


def _parse_iso_ts(value: Any) -> datetime | None:
    if value is None or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def validate_dataset_metadata(meta: Mapping[str, Any]) -> list[MedsFinding]:
    """Kiem tra metadata/dataset.json theo MEDS DatasetMetadataSchema."""
    findings: list[MedsFinding] = []
    for key in REQUIRED_DATASET_METADATA_KEYS:
        val = meta.get(key)
        if not isinstance(val, str) or not val.strip():
            findings.append(
                MedsFinding(
                    severity="ERROR",
                    rule_id="MEDS_METADATA_MISSING_FIELD",
                    location=f"dataset.json.{key}",
                    message=f"Thieu truong bat buoc `{key}` (chuoi khong rong).",
                )
            )

    created = meta.get("created_at")
    if isinstance(created, str) and created.strip() and _parse_iso_ts(created) is None:
        findings.append(
            MedsFinding(
                severity="ERROR",
                rule_id="MEDS_METADATA_INVALID_TIMESTAMP",
                location="dataset.json.created_at",
                message="`created_at` phai tuan thu dinh dang ISO-8601.",
            )
        )
    return findings


def validate_subject_splits(splits: Sequence[Mapping[str, Any]]) -> list[MedsFinding]:
    """Kiem tra metadata/subject_splits: khong cho phep subject_id chong lan giua cac split."""
    findings: list[MedsFinding] = []
    seen: dict[str, set[str]] = {}

    for idx, row in enumerate(splits):
        sid = row.get("subject_id")
        split_name = row.get("split")
        if sid is None or str(sid).strip() == "":
            findings.append(
                MedsFinding(
                    severity="ERROR",
                    rule_id="MEDS_SPLIT_MISSING_SUBJECT",
                    location=f"subject_splits[{idx}]",
                    message="Thieu `subject_id` trong bang subject_splits.",
                )
            )
            continue
        if not isinstance(split_name, str) or not split_name.strip():
            findings.append(
                MedsFinding(
                    severity="ERROR",
                    rule_id="MEDS_SPLIT_MISSING_NAME",
                    location=f"subject_splits[{idx}]",
                    message="Thieu ten `split` trong bang subject_splits.",
                )
            )
            continue

        sid_key = str(sid).strip()
        sp = split_name.strip()
        if sp not in CANONICAL_MEDS_SPLITS:
            findings.append(
                MedsFinding(
                    severity="WARNING",
                    rule_id="MEDS_NON_CANONICAL_SPLIT_NAME",
                    location=f"subject_splits[{idx}]",
                    message=f"Split '{sp}' khong thuoc bo chuan MEDS (train, tuning, held_out).",
                )
            )
        seen.setdefault(sid_key, set()).add(sp)

    for sid_key, split_set in sorted(seen.items()):
        if len(split_set) > 1:
            joined = ", ".join(sorted(split_set))
            findings.append(
                MedsFinding(
                    severity="ERROR",
                    rule_id="MEDS_SPLIT_SUBJECT_OVERLAP",
                    location=f"subject_id={sid_key}",
                    message=f"Ro ri du lieu: subject_id={sid_key} xuat hien o nhieu split ({joined}).",
                )
            )

    return findings


def validate_meds_shards(
    shards: Mapping[str, Sequence[Mapping[str, Any]]],
    known_codes: set[str] | None = None,
) -> list[MedsFinding]:
    """Kiem tra bat bien MEDS DataSchema tren mot tap cac shard da nap."""
    findings: list[MedsFinding] = []
    subject_home_shard: dict[str, str] = {}

    for shard_name, rows in sorted(shards.items()):
        closed_subjects_in_shard: set[str] = set()
        current_subject: str | None = None
        last_dt: datetime | None = None
        seen_dynamic_for_subject = False

        for row_idx, row in enumerate(rows):
            loc = f"{shard_name}[{row_idx}]"
            if "subject_id" not in row or "code" not in row or "time" not in row:
                findings.append(
                    MedsFinding(
                        severity="ERROR",
                        rule_id="MEDS_MISSING_CORE_COLUMN",
                        location=loc,
                        message="Moi ban ghi MEDS bat buoc co 3 cot: subject_id, time, code.",
                    )
                )
                continue

            raw_sid = row.get("subject_id")
            raw_code = row.get("code")
            raw_time = row.get("time")

            if raw_sid is None or str(raw_sid).strip() == "":
                findings.append(
                    MedsFinding(
                        severity="ERROR",
                        rule_id="MEDS_NULL_SUBJECT_ID",
                        location=loc,
                        message="`subject_id` khong duoc rong/null.",
                    )
                )
                continue
            if not isinstance(raw_code, str) or not raw_code.strip():
                findings.append(
                    MedsFinding(
                        severity="ERROR",
                        rule_id="MEDS_NULL_CODE",
                        location=loc,
                        message="`code` khong duoc rong/null.",
                    )
                )
                continue

            sid = str(raw_sid).strip()
            code = raw_code.strip()

            if known_codes is not None and code not in known_codes:
                findings.append(
                    MedsFinding(
                        severity="ERROR",
                        rule_id="MEDS_UNKNOWN_CODE",
                        location=loc,
                        message=f"Ma '{code}' khong co trong metadata/codes.",
                    )
                )

            home = subject_home_shard.get(sid)
            if home is not None and home != shard_name:
                findings.append(
                    MedsFinding(
                        severity="ERROR",
                        rule_id="MEDS_SUBJECT_SPLIT_ACROSS_SHARDS",
                        location=loc,
                        message=f"subject_id={sid} bi chia cat giua shard '{home}' va '{shard_name}'.",
                    )
                )
            else:
                subject_home_shard[sid] = shard_name

            if sid != current_subject:
                if current_subject is not None:
                    closed_subjects_in_shard.add(current_subject)
                if sid in closed_subjects_in_shard:
                    findings.append(
                        MedsFinding(
                            severity="ERROR",
                            rule_id="MEDS_SUBJECT_NOT_CONTIGUOUS",
                            location=loc,
                            message=f"Du lieu cua subject_id={sid} khong nam lien ke nhau trong '{shard_name}'.",
                        )
                    )
                current_subject = sid
                last_dt = None
                seen_dynamic_for_subject = False

            is_static = raw_time is None or (isinstance(raw_time, str) and raw_time.strip() == "")
            if is_static:
                if seen_dynamic_for_subject:
                    findings.append(
                        MedsFinding(
                            severity="ERROR",
                            rule_id="MEDS_EVENTS_NOT_TIME_SORTED",
                            location=loc,
                            message=f"Ban ghi tinh (time=null) cua subject_id={sid} nam sau ban ghi co thoi gian.",
                        )
                    )
            else:
                dt = _parse_iso_ts(raw_time)
                if dt is None:
                    findings.append(
                        MedsFinding(
                            severity="ERROR",
                            rule_id="MEDS_INVALID_EVENT_TIME",
                            location=loc,
                            message=f"Gia tri `time` khong phai ISO-8601 hop le: '{raw_time}'.",
                        )
                    )
                else:
                    if last_dt is not None and dt < last_dt:
                        findings.append(
                            MedsFinding(
                                severity="ERROR",
                                rule_id="MEDS_EVENTS_NOT_TIME_SORTED",
                                location=loc,
                                message=(
                                    f"Su kien cua subject_id={sid} khong sap xep theo thoi gian "
                                    f"({dt.isoformat()} < {last_dt.isoformat()})."
                                ),
                            )
                        )
                    last_dt = dt
                    seen_dynamic_for_subject = True

    return findings


def _load_table(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as fh:
            return [dict(r) for r in csv.DictReader(fh)]
    if suffix in (".jsonl", ".ndjson"):
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    raise ValueError(f"Tep {path} phai chua danh sach ban ghi JSON/NDJSON/CSV.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MEDS Dataset Structural Validator")
    parser.add_argument("--metadata", default=None, help="Duong dan metadata/dataset.json.")
    parser.add_argument("--splits", default=None, help="Duong dan subject_splits (csv/json/jsonl).")
    parser.add_argument("--codes", default=None, help="Duong dan codes metadata (csv/json/jsonl).")
    parser.add_argument("--shards-dir", default=None, help="Thu muc chua cac tep shard (csv/json/jsonl).")
    args = parser.parse_args(argv)

    findings: list[MedsFinding] = []
    known_codes: set[str] | None = None

    if args.metadata:
        meta_data = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
        findings.extend(validate_dataset_metadata(meta_data))

    if args.splits:
        findings.extend(validate_subject_splits(_load_table(Path(args.splits))))

    if args.codes:
        code_rows = _load_table(Path(args.codes))
        known_codes = {
            str(r["code"]).strip() for r in code_rows if r.get("code") is not None and str(r["code"]).strip()
        }

    if args.shards_dir:
        shards_root = Path(args.shards_dir)
        shards: dict[str, list[dict[str, Any]]] = {}
        for p in sorted(shards_root.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".csv", ".json", ".jsonl", ".ndjson"):
                shards[p.relative_to(shards_root).as_posix()] = _load_table(p)
        findings.extend(validate_meds_shards(shards, known_codes=known_codes))

    for item in findings:
        sys.stderr.write(item.format_line() + "\n")

    return 1 if any(f.severity == "ERROR" for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
