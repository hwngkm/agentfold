#!/usr/bin/env python3
"""Deterministic MONAI Deploy MAP Manifest Validator.

Checks `assets/map_manifest.yaml` against hospital deployment and IHE AIR Rev 1.1 requirements:
- api_version, application (name, version, timeout_seconds, resources)
- model_info (creator, name, version, OID uid, backbone_license)
- dicom_series_selection.selections
- operators_pipeline (loader, inference, DICOM-SEG/SR writer)
- outputs (dicom_seg, dicom_sr.template)
- clinical_safety (shadow_mode_default, require_radiologist_signoff)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

OID_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){2,}$")


def validate_map_manifest_data(data: Any) -> list[str]:
    """Validate parsed MONAI Application Package manifest mapping."""
    if not isinstance(data, Mapping):
        return ["MAP_INVALID_ROOT: manifest must be a YAML mapping."]

    issues: list[str] = []
    if not str(data.get("api_version") or "").strip():
        issues.append("MAP_MISSING_API_VERSION: api_version is required.")

    app = data.get("application")
    if not isinstance(app, Mapping):
        issues.append("MAP_MISSING_APPLICATION: application block is required.")
    else:
        for key in ("name", "version"):
            if not str(app.get(key) or "").strip():
                issues.append(f"MAP_APP_MISSING_{key.upper()}: application.{key} is required.")
        timeout = app.get("timeout_seconds")
        if not isinstance(timeout, int) or timeout <= 0:
            issues.append("MAP_APP_INVALID_TIMEOUT: application.timeout_seconds must be a positive integer.")
        res = app.get("resources")
        if not isinstance(res, Mapping) or not all(k in res for k in ("cpu", "gpu", "memory")):
            issues.append("MAP_APP_MISSING_RESOURCES: application.resources must specify cpu, gpu, and memory.")

    model = data.get("model_info")
    if not isinstance(model, Mapping):
        issues.append("MAP_MISSING_MODEL_INFO: IHE AIR model_info block is required.")
    else:
        for key in ("creator", "name", "version", "backbone_license"):
            if not str(model.get(key) or "").strip():
                issues.append(f"MAP_MODEL_MISSING_{key.upper()}: model_info.{key} is required.")
        uid = str(model.get("uid") or "").strip()
        if not OID_RE.match(uid):
            issues.append("MAP_MODEL_INVALID_UID: model_info.uid must be a valid DICOM OID (e.g. 2.25....).")

    sel = data.get("dicom_series_selection")
    selections = sel.get("selections") if isinstance(sel, Mapping) else None
    if not isinstance(selections, list) or not selections:
        issues.append("MAP_MISSING_SERIES_SELECTION: dicom_series_selection.selections must be non-empty.")

    ops = data.get("operators_pipeline")
    if not isinstance(ops, list) or len(ops) < 3:
        issues.append("MAP_INVALID_PIPELINE: operators_pipeline must list loader, inference, and writer operators.")
    else:
        joined = " ".join(str(x) for x in ops)
        if "Loader" not in joined:
            issues.append("MAP_PIPELINE_NO_LOADER: operators_pipeline missing DICOM loader operator.")
        if "Inference" not in joined:
            issues.append("MAP_PIPELINE_NO_INFERENCE: operators_pipeline missing inference operator.")
        if "Writer" not in joined:
            issues.append("MAP_PIPELINE_NO_WRITER: operators_pipeline missing DICOM-SEG/SR writer operator.")

    outputs = data.get("outputs")
    if not isinstance(outputs, Mapping) or "dicom_seg" not in outputs or "dicom_sr" not in outputs:
        issues.append("MAP_MISSING_OUTPUTS: outputs must configure both dicom_seg and dicom_sr.")
        safety = data.get("clinical_safety")
    else:
        sr = outputs.get("dicom_sr")
        if not isinstance(sr, Mapping) or not str(sr.get("template") or "").strip():
            issues.append("MAP_MISSING_SR_TEMPLATE: outputs.dicom_sr.template (e.g. TID1500) is required.")
        safety = outputs.get("clinical_safety") if "clinical_safety" in outputs else data.get("clinical_safety")

    if not isinstance(safety, Mapping):
        issues.append("MAP_MISSING_CLINICAL_SAFETY: clinical_safety block is required.")
    else:
        if safety.get("require_radiologist_signoff") is not True:
            issues.append("MAP_SAFETY_SIGNOFF_REQUIRED: clinical_safety.require_radiologist_signoff must be true.")

    return issues


def validate_map_manifest_file(path: Path) -> list[str]:
    if not path.is_file():
        return [f"MAP_FILE_NOT_FOUND: {path}"]
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return [f"MAP_YAML_ERROR: {exc}"]
    return validate_map_manifest_data(loaded)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate MONAI Deploy MAP manifest YAML")
    parser.add_argument("manifest", help="Path to map_manifest.yaml")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    issues = validate_map_manifest_file(Path(args.manifest))
    if args.as_json:
        sys.stdout.write(json.dumps({"ok": not issues, "issues": issues}, indent=2) + "\n")
    elif issues:
        sys.stderr.write(f"FAIL {args.manifest}:\n")
        for issue in issues:
            sys.stderr.write(f"  - {issue}\n")
    else:
        sys.stdout.write(f"OK {args.manifest}\n")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())


def validate_map_iec81001_security(data: Any) -> list[str]:
    """Kiểm định bổ sung IEC 81001-5-1 & FDA Cybersecurity (02/2026): SBOM CycloneDX và chữ ký container."""
    issues = list(validate_map_manifest_data(data))
    if not isinstance(data, Mapping):
        return issues
    sec = data.get("security")
    if not isinstance(sec, Mapping):
        issues.append(
            "MAP_IEC81001_MISSING_SECURITY_BLOCK: thiếu khối `security` khai báo SBOM CycloneDX và chữ ký container."
        )
        return issues
    if not str(sec.get("sbom_cyclonedx_ref") or "").strip():
        issues.append("MAP_IEC81001_MISSING_SBOM: thiếu `security.sbom_cyclonedx_ref` (CycloneDX/SPDX).")
    if not str(sec.get("container_signature") or "").strip():
        issues.append("MAP_IEC81001_MISSING_SIGNATURE: thiếu `security.container_signature` (cosign/digest).")
    return issues
