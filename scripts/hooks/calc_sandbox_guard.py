#!/usr/bin/env python3
"""Clinical Calculator Sandbox Guard cho agentfold.

Dam bao ma nguon agent/prompt xu ly thang diem lam sang hoac tinh lieu thuoc
phai dinh tuyen qua cong cu thuc thi Python tat dinh trong hop cat, khong de LLM
tu tinh nham bang token ngon ngu.

Kich hoat chi khi compliance_profile thuoc ('vn-pdpl-2025', 'healthcare-samd-intl').
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_HOOK_DIR = Path(__file__).resolve().parent
if str(_HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOK_DIR))

from phi_egress_guard import (  # noqa: E402
    STRICT_EGRESS_PROFILES,
    extract_hook_payload,
    iter_repo_files,
    load_compliance_profile,
)

ENFORCED_PATH_SEGMENTS = ("src/agents/", "src/llm/", "agents/", "prompts/")

CLINICAL_FORMULA_RE = re.compile(
    r"(?i)\b("
    r"egfr|ckd-epi|cockcroft[- ]gault|meld|cha2ds2[- ]vasc|has[- ]bled|"
    r"wells\s+score|sofa\s+score|qsofa|curb-65|apgar|apache\s*ii|"
    r"bmi\s+calc|mg/kg|mcg/kg/min|creatinine\s+clearance|pediatric\s+dos(?:e|ing)"
    r")\b"
)

SANDBOX_MARKER_RE = re.compile(
    r"(?i)("
    r"medcalc[_-]sandbox|python[_-]sandbox|execute[_-]python|"
    r"deterministic[_-]calc|@clinical_calculator|calc_sandbox:\s*verified"
    r")"
)

IGNORE_MARKER = "calc-guard: ignore"


@dataclass(frozen=True)
class CalcFinding:
    path: str
    formulas: tuple[str, ...]
    message: str

    def format_line(self) -> str:
        return f"[CALC_SANDBOX_REQUIRED] {self.path} - {self.message}"


def _is_enforced_path(path_hint: str) -> bool:
    norm = path_hint.replace("\\", "/").lstrip("./")
    return any(seg in norm for seg in ENFORCED_PATH_SEGMENTS)


def scan_calc_text(
    text: str,
    path_hint: str,
    compliance_profile: str = "none",
) -> list[CalcFinding]:
    """Ham thuan kiem tra tep ma agent/prompt co nhac cong thuc lam sang ma thieu hop cat."""
    if compliance_profile not in STRICT_EGRESS_PROFILES:
        return []
    if not text or not _is_enforced_path(path_hint):
        return []
    if IGNORE_MARKER in text:
        return []

    found = tuple(sorted({m.group(0).lower() for m in CLINICAL_FORMULA_RE.finditer(text)}))
    if found and not SANDBOX_MARKER_RE.search(text):
        preview = ", ".join(found[:4])
        return [
            CalcFinding(
                path=path_hint,
                formulas=found,
                message=(
                    f"Phat hien cong thuc/lieu lam sang ({preview}) trong ma agent/prompt "
                    "nhung khong thay khai bao dinh tuyen hop cat (vi du: medcalc_sandbox, "
                    "python_sandbox, deterministic_calc, hoac `# calc-guard: ignore`)."
                ),
            )
        ]
    return []


def scan_calc_file(
    file_path: Path,
    compliance_profile: str = "none",
    repo_root: Path | None = None,
) -> list[CalcFinding]:
    if not file_path.is_file():
        return []
    rel = file_path.as_posix()
    if repo_root is not None:
        try:
            rel = file_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            pass
    if not _is_enforced_path(rel):
        return []
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return scan_calc_text(text, path_hint=rel, compliance_profile=compliance_profile)


def run_pretooluse_hook(raw_stdin: str, repo_root: Path | None = None) -> int:
    if os.environ.get("AGENTCTL_HOOKS", "").strip().lower() == "off":
        return 0
    if not raw_stdin.strip():
        return 0

    _, tool_input = extract_hook_payload(raw_stdin)
    if not tool_input:
        return 0

    root = repo_root or Path.cwd()
    profile = load_compliance_profile(root)
    if profile not in STRICT_EGRESS_PROFILES:
        return 0

    path_hint = str(
        tool_input.get("file_path")
        or tool_input.get("TargetFile")
        or tool_input.get("Path")
        or tool_input.get("path")
        or ""
    )
    if not path_hint or not _is_enforced_path(path_hint):
        return 0

    parts: list[str] = []
    for key in ("content", "Content", "CodeContent", "new_string", "ReplacementContent", "Replacement"):
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            parts.append(val)
    for list_key in ("edits", "Edits", "ReplacementChunks"):
        items = tool_input.get(list_key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    for subkey in ("new_string", "ReplacementContent", "Replacement", "content", "Content"):
                        subval = item.get(subkey)
                        if isinstance(subval, str) and subval:
                            parts.append(subval)

    findings = scan_calc_text("\n".join(parts), path_hint=path_hint, compliance_profile=profile)
    if findings:
        sys.stderr.write("calc_sandbox_guard: chan ghi ma tinh toan lam sang khong co hop cat.\n")
        for item in findings:
            sys.stderr.write(f"  - {item.format_line()}\n")
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clinical Calculator Sandbox Guard")
    parser.add_argument("--hook", action="store_true", help="Chay che do PreToolUse hook.")
    parser.add_argument("--scan-repo", action="store_true", help="Quet toan bo kho (che do CI).")
    parser.add_argument("--profile", default=None, help="Ghi de compliance_profile.")
    parser.add_argument("--root", default=".", help="Thu muc goc kho luu tru.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if args.hook or not args.scan_repo:
        try:
            raw = sys.stdin.read()
        except (OSError, UnicodeDecodeError):
            return 0
        return run_pretooluse_hook(raw, repo_root=root)

    profile = args.profile or load_compliance_profile(root)
    findings: list[CalcFinding] = []
    for path in iter_repo_files(root):
        findings.extend(scan_calc_file(path, compliance_profile=profile, repo_root=root))

    if findings:
        sys.stderr.write(f"calc_sandbox_guard: phat hien {len(findings)} vi pham:\n")
        for item in findings:
            sys.stderr.write(f"  - {item.format_line()}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
