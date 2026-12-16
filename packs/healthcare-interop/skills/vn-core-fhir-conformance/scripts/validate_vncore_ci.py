#!/usr/bin/env python3
"""VN Core FHIR IG v0.10.0 Pinning & Cross-Resource Graph Validator (pure-stdlib).

Dong 3 khoang trong chinh khi kiem dinh VN Core FHIR trong CI:
1. Chan bay SemVer (khong dung `latest` hoac goi cu `1.0.0` nam 2024 duoi canonical
   `http://fhir.ehealth.gov.vn/core/`) va xac minh SHA-256 cua tep `.tgz` cuc bo.
2. Dong cac diem mu cua FHIRPath don tai nguyen: lech benh nhan giua cac tai nguyen
   lien ket, dao nguoc moc thoi gian (ket qua truoc lay mau), tham chieu noi bo Bundle
   khong giai quyet duoc, authoring truc tiep tren profile cha VNCoreDiagnosticReport,
   dinh dang dinh danh VN (CCCD 12 so, BHYT 10/15, CSKCB 5 so, ngay YYYY-MM-DD), va
   doi soat tong tai chinh trong Claim/ExplanationOfBenefit.
3. Tuy chon goi `validator_cli.jar` tro thang toi tep `.tgz` cuc bo khi bat `--run-java`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

VNCORE_EXPECTED_VERSION = "0.10.0"
VNCORE_CANONICAL_PREFIX = "http://fhir.hl7.org.vn/core"
LEGACY_2024_CANONICAL = "http://fhir.ehealth.gov.vn/core"

VNCORE_KNOWN_PACKAGES = frozenset(
    {
        "hl7.fhir.vn.core",
        "hl7.fhir.vn.core.base",
        "hl7.fhir.vn.pharmacy",
        "hl7.fhir.vn.patient-access",
        "hl7.fhir.vn.bhyt.submission",
        "hl7.fhir.vn.legal",
        "hl7.fhir.vn.terminology.clinical",
        "hl7.fhir.vn.terminology.traditional-medicine",
        "hl7.fhir.vn.device",
    }
)

# Cac profile cha khong ho tro authoring truc tiep trong VN Core v0.10.0 [CAN-KIEM-CHUNG]
ABSTRACT_PARENT_PROFILES = frozenset(
    {
        "http://fhir.hl7.org.vn/core/StructureDefinition/VNCoreDiagnosticReport",
    }
)

UNPINNED_LATEST_RE = re.compile(
    r"hl7\.fhir\.vn\.[a-z0-9._-]+(?:#|@)latest\b",
    re.IGNORECASE,
)
LEGACY_100_RE = re.compile(
    r"hl7\.fhir\.vn\.core(?:#|@)1\.0\.0\b",
    re.IGNORECASE,
)
CLI_REGISTRY_IG_RE = re.compile(
    r"-ig\s+[\"']?(?P<pkg>hl7\.fhir\.vn\.[a-z0-9._-]+)(?:#(?P<ver>[0-9A-Za-z._-]+))?[\"']?(?!\S*\.tgz)",
    re.IGNORECASE,
)

CCCD_SYSTEM_HINT = ("cccd", "citizen-id", "dinh-danh")
BHYT_SYSTEM_HINT = ("bhyt", "health-insurance", "insurance")
CSKCB_SYSTEM_HINT = ("cskcb", "facility", "ma-cskcb")

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T.*)?$")
DMY_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
BHYT_15_VALID_RE = re.compile(r"^[A-Z]{2}[1-5][0-9]{12}$")


@dataclass(frozen=True)
class ConformanceFinding:
    severity: str  # "ERROR" | "WARNING"
    rule_id: str
    location: str
    message: str

    def format_line(self) -> str:
        return f"[{self.severity}][{self.rule_id}] {self.location} - {self.message}"


def validate_package_config(text: str, path_hint: str = "<config>") -> list[ConformanceFinding]:
    """Kiem tra cau hinh CI/SUSHI/validator de chan bay SemVer 1.0.0 va tai tu registry."""
    findings: list[ConformanceFinding] = []
    if not text:
        return findings

    for line_no, line in enumerate(text.splitlines(), start=1):
        loc = f"{path_hint}:{line_no}"

        if LEGACY_2024_CANONICAL in line.lower() or LEGACY_100_RE.search(line):
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_LEGACY_2024_PACKAGE",
                    location=loc,
                    message=(
                        "Phat hien goi/canonical cu nam 2024 (1.0.0 / fhir.ehealth.gov.vn). "
                        "Hay ghim hl7.fhir.vn.core#0.10.0 voi canonical http://fhir.hl7.org.vn/core."
                    ),
                )
            )

        if UNPINNED_LATEST_RE.search(line):
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_SEMVER_TRAP_UNPINNED",
                    location=loc,
                    message=("Cam dung `latest` cho goi hl7.fhir.vn.* vi SemVer 1.0.0 (2024) > 0.10.0."),
                )
            )

        for match in CLI_REGISTRY_IG_RE.finditer(line):
            pkg = match.group("pkg")
            ver = match.group("ver")
            if not ver:
                findings.append(
                    ConformanceFinding(
                        severity="ERROR",
                        rule_id="VNCORE_SEMVER_TRAP_UNPINNED",
                        location=loc,
                        message=(
                            f"Thieu phien ban sau `-ig {pkg}` (de lay nham 1.0.0 nam 2024). "
                            "Hay tro `-ig` truc tiep toi tep .tgz cuc bo da kiem SHA-256."
                        ),
                    )
                )
            elif ver == VNCORE_EXPECTED_VERSION:
                findings.append(
                    ConformanceFinding(
                        severity="ERROR",
                        rule_id="VNCORE_REGISTRY_NOT_MIRRORED",
                        location=loc,
                        message=(
                            f"`-ig {pkg}#{ver}` se tim tren packages.fhir.org va that bai khi ban "
                            "0.10.0 chua mirror. Hay tro thang toi duong dan tep .tgz cuc bo."
                        ),
                    )
                )

    return findings


def sha256_file(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_tgz_lockfile(
    lock_data: dict[str, Any],
    tgz_dir: Path,
) -> list[ConformanceFinding]:
    """Doi chieu danh sach tep .tgz VN Core cuc bo voi bang checksum SHA-256."""
    findings: list[ConformanceFinding] = []
    packages = lock_data.get("packages")
    if not isinstance(packages, list) or not packages:
        return [
            ConformanceFinding(
                severity="ERROR",
                rule_id="VNCORE_LOCKFILE_EMPTY",
                location="vncore-packages.lock.json",
                message="Lockfile phai khai bao danh sach `packages` khong rong.",
            )
        ]

    for idx, entry in enumerate(packages):
        loc = f"packages[{idx}]"
        if not isinstance(entry, dict):
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_LOCKFILE_INVALID_ENTRY",
                    location=loc,
                    message="Moi muc trong `packages` phai la object.",
                )
            )
            continue

        pkg_id = str(entry.get("id", "")).strip()
        version = str(entry.get("version", "")).strip()
        filename = str(entry.get("file", "")).strip()
        expected_sha = str(entry.get("sha256", "")).strip().lower()

        if pkg_id not in VNCORE_KNOWN_PACKAGES:
            findings.append(
                ConformanceFinding(
                    severity="WARNING",
                    rule_id="VNCORE_UNKNOWN_PACKAGE_ID",
                    location=loc,
                    message=f"Ma goi '{pkg_id}' khong nam trong 9 goi VN Core v0.10.0 da biet.",
                )
            )

        if version != VNCORE_EXPECTED_VERSION:
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_VERSION_MISMATCH",
                    location=loc,
                    message=f"Goi '{pkg_id}' khai bao version '{version}', ky vong '{VNCORE_EXPECTED_VERSION}'.",
                )
            )

        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_INVALID_SHA256",
                    location=loc,
                    message=f"Goi '{pkg_id}' thieu ma bam SHA-256 hop le (64 ky tu hex).",
                )
            )
            continue

        tgz_path = tgz_dir / filename
        if not filename.endswith(".tgz") or not tgz_path.is_file():
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_TGZ_MISSING",
                    location=loc,
                    message=f"Khong tim thay tep .tgz cuc bo: {tgz_path.as_posix()}",
                )
            )
            continue

        actual_sha = sha256_file(tgz_path)
        if actual_sha != expected_sha:
            findings.append(
                ConformanceFinding(
                    severity="ERROR",
                    rule_id="VNCORE_SHA256_MISMATCH",
                    location=loc,
                    message=(
                        f"SHA-256 cua '{filename}' khong khop (ky vong {expected_sha[:12]}..., "
                        f"thuc te {actual_sha[:12]}...)."
                    ),
                )
            )

    return findings


def _parse_iso_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _extract_ref(obj: Any) -> str | None:
    if isinstance(obj, dict):
        ref = obj.get("reference")
        if isinstance(ref, str) and ref.strip():
            return ref.strip()
    return None


def _collect_references(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("reference")
        if isinstance(ref, str) and ref.strip():
            out.append(ref.strip())
        for val in node.values():
            _collect_references(val, out)
    elif isinstance(node, list):
        for item in node:
            _collect_references(item, out)


def _resource_patient_ref(res: dict[str, Any]) -> str | None:
    for field in ("subject", "patient", "beneficiary"):
        ref = _extract_ref(res.get(field))
        if ref:
            return ref
    return None


def _check_vn_identifiers(res: dict[str, Any], loc: str) -> list[ConformanceFinding]:
    findings: list[ConformanceFinding] = []
    rtype = str(res.get("resourceType", ""))

    identifiers = res.get("identifier")
    if isinstance(identifiers, list):
        for idx, ident in enumerate(identifiers):
            if not isinstance(ident, dict):
                continue
            system = str(ident.get("system", "")).lower()
            value = str(ident.get("value", "")).strip()
            id_loc = f"{loc}.identifier[{idx}]"

            if any(h in system for h in CCCD_SYSTEM_HINT):
                if not re.fullmatch(r"\d{12}", value):
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="VN_CCCD_FORMAT",
                            location=id_loc,
                            message="So CCCD phai gom dung 12 chu so (vn-cccd-format).",
                        )
                    )
            elif any(h in system for h in BHYT_SYSTEM_HINT):
                if not (re.fullmatch(r"\d{10}", value) or BHYT_15_VALID_RE.fullmatch(value)):
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="VN_BHYT_FORMAT",
                            location=id_loc,
                            message="Ma BHYT phai gom 10 chu so hien hanh hoac 15 ky tu lich su hop le.",
                        )
                    )
            elif rtype == "Organization" and any(h in system for h in CSKCB_SYSTEM_HINT):
                if not re.fullmatch(r"\d{5}", value):
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="VN_CSKCB_FORMAT",
                            location=id_loc,
                            message="Ma co so kham chua benh (CSKCB) phai gom dung 5 chu so.",
                        )
                    )

    if rtype == "Coverage":
        period = res.get("period")
        if isinstance(period, dict):
            for key in ("start", "end"):
                val = period.get(key)
                if isinstance(val, str) and val.strip():
                    if DMY_DATE_RE.match(val.strip()) or not ISO_DATE_RE.match(val.strip()):
                        findings.append(
                            ConformanceFinding(
                                severity="ERROR",
                                rule_id="VN_COVERAGE_PERIOD_FORMAT",
                                location=f"{loc}.period.{key}",
                                message="Coverage.period phai dung dinh dang FHIR YYYY-MM-DD (khong dung DD/MM/YYYY).",
                            )
                        )

    return findings


def validate_fhir_bundle_graph(bundle: dict[str, Any]) -> list[ConformanceFinding]:
    """Kiem tra cac diem mu lien tai nguyen trong FHIR Bundle ma FHIRPath don le bo sot."""
    findings: list[ConformanceFinding] = []
    if bundle.get("resourceType") != "Bundle":
        return [
            ConformanceFinding(
                severity="ERROR",
                rule_id="FHIR_NOT_A_BUNDLE",
                location="Bundle",
                message="Tai nguyen dau vao phai co resourceType == 'Bundle'.",
            )
        ]

    entries = bundle.get("entry")
    if not isinstance(entries, list) or not entries:
        return [
            ConformanceFinding(
                severity="ERROR",
                rule_id="FHIR_BUNDLE_EMPTY",
                location="Bundle.entry",
                message="Bundle khong co phan tu entry nao.",
            )
        ]

    index: dict[str, dict[str, Any]] = {}
    ordered: list[tuple[str, dict[str, Any]]] = []

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        res = entry.get("resource")
        if not isinstance(res, dict):
            continue
        rtype = str(res.get("resourceType", "Unknown"))
        rid = str(res.get("id", "")).strip()
        loc = f"{rtype}/{rid}" if rid else f"entry[{idx}].{rtype}"
        ordered.append((loc, res))

        full_url = entry.get("fullUrl")
        if isinstance(full_url, str) and full_url.strip():
            index[full_url.strip()] = res
        if rid:
            index[f"{rtype}/{rid}"] = res

    require_internal_resolution = str(bundle.get("type", "")).lower() in {
        "document",
        "collection",
        "transaction",
        "message",
    }

    for loc, res in ordered:
        rtype = str(res.get("resourceType", ""))

        meta = res.get("meta")
        if isinstance(meta, dict) and isinstance(meta.get("profile"), list):
            for prof in meta["profile"]:
                if isinstance(prof, str) and prof.split("|", 1)[0] in ABSTRACT_PARENT_PROFILES:
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="VNCORE_ABSTRACT_PARENT_PROFILE",
                            location=f"{loc}.meta.profile",
                            message=(
                                f"Khong authoring truc tiep tren profile cha '{prof}'; "
                                "hay dung profile con theo mien (vi du VNCoreDiagnosticReportLab)."
                            ),
                        )
                    )

        findings.extend(_check_vn_identifiers(res, loc))

        refs: list[str] = []
        _collect_references(res, refs)
        for ref in refs:
            if ref.startswith(("http://", "https://")) and ref not in index:
                continue
            if require_internal_resolution and ref not in index:
                findings.append(
                    ConformanceFinding(
                        severity="ERROR",
                        rule_id="FHIR_UNRESOLVED_BUNDLE_REF",
                        location=loc,
                        message=f"Tham chieu noi bo '{ref}' khong ton tai trong Bundle.",
                    )
                )

        src_patient = _resource_patient_ref(res)
        if src_patient:
            linked_refs: list[str] = []
            for key in ("result", "specimen", "derivedFrom", "basedOn"):
                val = res.get(key)
                if isinstance(val, list):
                    for item in val:
                        r = _extract_ref(item)
                        if r:
                            linked_refs.append(r)
                else:
                    r = _extract_ref(val)
                    if r:
                        linked_refs.append(r)
            enc_ref = _extract_ref(res.get("encounter"))
            if enc_ref:
                linked_refs.append(enc_ref)

            for target_ref in linked_refs:
                target = index.get(target_ref)
                if target is None:
                    continue
                target_patient = _resource_patient_ref(target)
                if target_patient and target_patient != src_patient:
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="FHIR_CROSS_RESOURCE_PATIENT_MISMATCH",
                            location=loc,
                            message=(
                                f"Lech benh nhan: {loc} tro toi '{src_patient}' nhung tai nguyen "
                                f"lien ket '{target_ref}' tro toi '{target_patient}'."
                            ),
                        )
                    )

        if rtype == "DiagnosticReport":
            issued_dt = _parse_iso_dt(res.get("issued"))
            if issued_dt is not None:
                for key in ("result", "specimen"):
                    items = res.get(key)
                    if not isinstance(items, list):
                        continue
                    for item in items:
                        t_ref = _extract_ref(item)
                        target = index.get(t_ref) if t_ref else None
                        if target is None:
                            continue
                        earlier_dt = _parse_iso_dt(target.get("effectiveDateTime"))
                        if earlier_dt is None and isinstance(target.get("collection"), dict):
                            earlier_dt = _parse_iso_dt(target["collection"].get("collectedDateTime"))
                        if earlier_dt is not None and issued_dt < earlier_dt:
                            findings.append(
                                ConformanceFinding(
                                    severity="ERROR",
                                    rule_id="FHIR_TEMPORAL_INCONSISTENCY",
                                    location=loc,
                                    message=(
                                        f"Thoi gian ket qua ({issued_dt.isoformat()}) som hon "
                                        f"thoi gian thuc hien/lay mau cua '{t_ref}' ({earlier_dt.isoformat()})."
                                    ),
                                )
                            )

        if rtype in ("Claim", "ExplanationOfBenefit"):
            total_obj = res.get("total")
            total_val: float | None = None
            if isinstance(total_obj, dict) and isinstance(total_obj.get("value"), (int, float)):
                total_val = float(total_obj["value"])
            elif isinstance(total_obj, list):
                for entry_t in total_obj:
                    if isinstance(entry_t, dict) and isinstance(entry_t.get("amount"), dict):
                        val_n = entry_t["amount"].get("value")
                        if isinstance(val_n, (int, float)):
                            total_val = float(val_n)
                            break

            items = res.get("item")
            if total_val is not None and isinstance(items, list) and items:
                item_nets: list[float] = []
                for it in items:
                    if isinstance(it, dict) and isinstance(it.get("net"), dict):
                        nv = it["net"].get("value")
                        if isinstance(nv, (int, float)):
                            item_nets.append(float(nv))
                if item_nets and abs(sum(item_nets) - total_val) > 0.01:
                    findings.append(
                        ConformanceFinding(
                            severity="ERROR",
                            rule_id="FHIR_FINANCIAL_IMBALANCE",
                            location=loc,
                            message=(
                                f"Tong tai chinh khong khop: total={total_val:.2f} "
                                f"khac tong item.net={sum(item_nets):.2f}."
                            ),
                        )
                    )

    return findings


def run_java_validator(
    validator_jar: Path,
    tgz_paths: Sequence[Path],
    bundle_path: Path,
) -> tuple[int, str]:
    """Goi validator_cli.jar tro truc tiep toi cac tep .tgz cuc bo (khong qua registry)."""
    cmd = ["java", "-jar", str(validator_jar), str(bundle_path), "-version", "4.0.1"]
    for tgz in tgz_paths:
        cmd.extend(["-ig", str(tgz)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, output.strip()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VN Core FHIR v0.10.0 Pinning & Graph Validator")
    parser.add_argument("--check-config", action="append", default=[], help="Tep cau hinh can quet bay SemVer.")
    parser.add_argument("--lockfile", default=None, help="Duong dan vncore-packages.lock.json.")
    parser.add_argument("--tgz-dir", default=None, help="Thu muc chua tep .tgz VN Core cuc bo.")
    parser.add_argument("--bundle", action="append", default=[], help="Tep FHIR Bundle JSON can kiem tra.")
    parser.add_argument("--run-java", action="store_true", help="Goi them validator_cli.jar neu da cai Java.")
    parser.add_argument("--validator-jar", default=None, help="Duong dan validator_cli.jar.")
    args = parser.parse_args(argv)

    findings: list[ConformanceFinding] = []
    pinned_tgz: list[Path] = []

    for cfg in args.check_config:
        p = Path(cfg)
        if p.is_file():
            findings.extend(validate_package_config(p.read_text(encoding="utf-8"), path_hint=p.as_posix()))

    if args.lockfile and args.tgz_dir:
        lock_path = Path(args.lockfile)
        tgz_root = Path(args.tgz_dir)
        lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
        findings.extend(verify_tgz_lockfile(lock_data, tgz_root))
        for item in lock_data.get("packages", []):
            if isinstance(item, dict) and isinstance(item.get("file"), str):
                candidate = tgz_root / item["file"]
                if candidate.is_file():
                    pinned_tgz.append(candidate)

    for b_str in args.bundle:
        bp = Path(b_str)
        bundle_data = json.loads(bp.read_text(encoding="utf-8"))
        findings.extend(validate_fhir_bundle_graph(bundle_data))
        if args.run_java and args.validator_jar:
            rc, out = run_java_validator(Path(args.validator_jar), pinned_tgz, bp)
            if rc != 0:
                findings.append(
                    ConformanceFinding(
                        severity="ERROR",
                        rule_id="VNCORE_JAVA_VALIDATOR_FAILED",
                        location=bp.as_posix(),
                        message=f"validator_cli.jar tra ma {rc}:\n{out[:1000]}",
                    )
                )

    errors = [f for f in findings if f.severity == "ERROR"]
    for item in findings:
        sys.stderr.write(item.format_line() + "\n")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())


# ---------------------------------------------------------------------------
# v2.0.1 / v2.1 Upgrades: VN Core IG v0.10.0 (23/09/2026) Contract Extensions
# ---------------------------------------------------------------------------

TXMODE_NA_RE = re.compile(r"(?i)(?:-tx\s+n/a\b|txMode\s*[:=]\s*[\"']?na\b)")
DEPRECATED_COPAY_EXT_RE = re.compile(r"copay-limit|copay-exemption|copay-accumulator-legacy", re.I)
INACTIVE_ICD10_VN_2026_SAMPLE = frozenset({"U07.0", "B34.2", "Z03.8", "J06.8", "K52.3"})


def validate_vncore_v0100_contracts(
    config_text: str, bundle: dict[str, Any] | None = None, source: str = "<input>"
) -> list[ConformanceFinding]:
    """Kiểm định hợp đồng phá vỡ của VN Core IG v0.10.0 (23/09/2026)."""
    findings: list[ConformanceFinding] = list(validate_package_config(config_text, source))

    if TXMODE_NA_RE.search(config_text):
        findings.append(
            ConformanceFinding(
                rule_id="VNCORE_TXMODE_NA_INVALID_EVIDENCE",
                severity="error",
                location=source,
                message="VN Core v0.10.0: báo cáo chạy với `txMode=na` / `-tx n/a` không được công nhận là bằng chứng kiểm chuẩn thuật ngữ.",
            )
        )

    if not isinstance(bundle, dict):
        return findings

    entries = bundle.get("entry") or []
    resources = [e.get("resource") for e in entries if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
    if bundle.get("resourceType") and bundle.get("resourceType") != "Bundle":
        resources = [bundle]

    for res in resources:
        rtype = str(res.get("resourceType") or "")
        profiles = (res.get("meta") or {}).get("profile") or []
        raw_blob = json.dumps(res, ensure_ascii=False)

        if DEPRECATED_COPAY_EXT_RE.search(raw_blob):
            findings.append(
                ConformanceFinding(
                    rule_id="VNCORE_DEPRECATED_COPAY_EXTENSION",
                    severity="error",
                    location=source,
                    message="ADR-0021 (v0.10.0): copay extension cũ đã đóng băng (0..0); chuyển lũy kế cùng chi trả sang CoverageEligibilityResponse (`annual-copay-accumulator`).",
                )
            )

        if rtype in {"Claim", "ExplanationOfBenefit"} and any(
            "CostStatement" in str(p) or "qd697" in str(p).lower() for p in profiles
        ):
            findings.append(
                ConformanceFinding(
                    rule_id="VNCORE_QD697_WRONG_RESOURCE",
                    severity="error",
                    location=source,
                    message="ADR-0021 (v0.10.0): bảng kê QĐ 697 phải dùng `VNCoreCostStatementInvoice` (Invoice) + `VNCoreCostStatementComposition`, không dùng Claim/EoB.",
                )
            )

        if rtype == "Patient":
            idents = res.get("identifier") or []
            has_cccd = any(
                any(h in str(i.get("system") or "").lower() for h in CCCD_SYSTEM_HINT)
                and str(i.get("value") or "").strip()
                for i in idents
                if isinstance(i, dict)
            )
            has_mrn_with_reason = any(
                ("mrn" in str(i.get("system") or "").lower() or str(i.get("type", {}).get("text", "")).upper() == "MRN")
                and str(i.get("value") or "").strip()
                for i in idents
                if isinstance(i, dict)
            ) and ("no-cccd-reason" in raw_blob.lower() or "data-absent-reason" in raw_blob.lower())
            if not (has_cccd or has_mrn_with_reason):
                findings.append(
                    ConformanceFinding(
                        rule_id="VNCORE_PATIENT_IDENTIFIER_MINIMUM",
                        severity="error",
                        location=source,
                        message="Vi phạm bất biến `vn-patient-identifier-minimum`: Patient phải có CCCD (0..1 MS) hoặc MRN kèm lý do bất khả kháng.",
                    )
                )

        if rtype == "Condition":
            for coding in (res.get("code") or {}).get("coding") or []:
                if isinstance(coding, dict) and str(coding.get("code") or "").strip() in INACTIVE_ICD10_VN_2026_SAMPLE:
                    findings.append(
                        ConformanceFinding(
                            rule_id="VNCORE_ICD10_INACTIVE_CODE",
                            severity="warning",
                            location=source,
                            message=f"Mã ICD-10 `{coding.get('code')}` thuộc nhóm 208 mã thu hồi inactive theo TT 06/2026 / QĐ 1849.",
                        )
                    )
    return findings
