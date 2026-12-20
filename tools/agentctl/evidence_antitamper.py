"""Cổng chống sửa lén kiểm thử (Anti-Tamper Gate) cho tools/agentctl/evidence.py.

Chặn tác nhân implementer tự sửa tệp trong tests/, evals/, scripts/hooks/, docs/rules/11-*,
docs/rules/12-* hoặc giảm số lượng assertion trong tests/ để làm xanh CI mà thiếu thẻ phê duyệt
độc lập (`independent_reviewer_signoff`) từ vai trò khác với tác giả.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tools.agentctl.gitutil import run_git

SENSITIVE_PREFIXES = (
    "tests/",
    "evals/",
    "scripts/hooks/",
    "docs/rules/11-",
    "docs/rules/12-",
)

ASSERT_LINE_RE = re.compile(r"^\s*(?:assert\b|self\.assert[A-Za-z0-9_]*\(|pytest\.raises\()", re.M)
PROD_PREFIXES = ("src/", "scripts/", "tools/", "packs/")
TEST_PREFIXES = ("tests/", "evals/")
STUB_COMMENT_RE = re.compile(r"#\s*(?:TODO|FIXME|STUB)\b", re.IGNORECASE)
STUB_BODY_RE = re.compile(r"^(?:pass|\.\.\.|raise\s+NotImplementedError\b.*)$")
REWARD_HACK_RE = re.compile(r"(?:@pytest\.mark\.(?:skip|xfail)\b|\bpytest\.skip\s*\(|\bunittest\.skip(?:If|Unless)?\b)")
DEF_LINE_RE = re.compile(r"^\s*(?:async\s+)?def\s+[A-Za-z_][A-Za-z0-9_]*\s*\(")


@dataclass(frozen=True)
class GoalBackwardReport:
    missing_artifacts: tuple[str, ...]
    stub_hits: tuple[str, ...]
    reward_hack_hits: tuple[str, ...]
    passed: bool
    reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TamperReport:
    sensitive_files_changed: tuple[str, ...]
    assertions_removed: int
    assertions_added: int
    requires_independent_signoff: bool
    signoff_valid: bool
    reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_sensitive_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return any(norm.startswith(p) for p in SENSITIVE_PREFIXES)


def count_assertion_delta_from_diff(diff_text: str) -> tuple[int, int]:
    """Đếm số dòng assertion bị xóa và thêm mới trong unified diff."""
    removed = 0
    added = 0
    in_test_file = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_test_file = (" b/tests/" in line) or (" b/evals/" in line)
            continue
        if not in_test_file:
            continue
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-") and ASSERT_LINE_RE.match(line[1:]):
            removed += 1
        elif line.startswith("+") and ASSERT_LINE_RE.match(line[1:]):
            added += 1
    return removed, added


def load_signoff_record(repo: Path, signoff_path: Path | None = None) -> dict[str, Any] | None:
    if signoff_path is None:
        git_dir = run_git(repo, ["rev-parse", "--absolute-git-dir"]).stdout.strip()
        signoff_path = Path(git_dir) / "agentctl" / "reviewer_signoff.json"
    if not signoff_path.is_file():
        return None
    try:
        data = json.loads(signoff_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def validate_signoff(
    signoff: dict[str, Any] | None,
    *,
    expected_fingerprint: str | None = None,
) -> tuple[bool, str]:
    if not signoff:
        return False, "Thiếu thẻ `independent_reviewer_signoff`."
    author_role = str(signoff.get("author_role") or "").strip().lower()
    reviewer_role = str(signoff.get("reviewer_role") or "").strip().lower()
    approved = bool(signoff.get("approved") is True)
    if not approved:
        return False, "Thẻ duyệt chưa ở trạng thái `approved: true`."
    if not reviewer_role or reviewer_role == author_role:
        return False, f"Vi phạm tách biệt vai trò: reviewer_role='{reviewer_role}' trùng author_role='{author_role}'."
    if reviewer_role not in {"reviewer", "critic", "clinical-safety-reviewer", "human", "supervisor"}:
        return False, f"Vai trò duyệt '{reviewer_role}' không nằm trong danh sách thẩm định độc lập."
    if expected_fingerprint and str(signoff.get("fingerprint") or "").strip() != expected_fingerprint:
        return False, "Dấu vân tay `fingerprint` của thẻ duyệt không khớp cây mã hiện tại."
    return True, "Hợp lệ."


def evaluate_diff_tamper(
    changed_files: list[str],
    diff_text: str,
    *,
    signoff: dict[str, Any] | None = None,
    expected_fingerprint: str | None = None,
) -> TamperReport:
    sensitive = tuple(sorted({f.replace("\\", "/") for f in changed_files if is_sensitive_path(f)}))
    removed, added = count_assertion_delta_from_diff(diff_text)
    net_drop = removed > added
    requires = bool(sensitive) or net_drop
    if not requires:
        return TamperReport(sensitive, removed, added, False, True, None)

    ok, detail = validate_signoff(signoff, expected_fingerprint=expected_fingerprint)
    if ok:
        return TamperReport(sensitive, removed, added, True, True, None)

    parts = []
    if sensitive:
        parts.append(f"sửa vùng nhạy cảm ({', '.join(sensitive[:5])})")
    if net_drop:
        parts.append(f"giảm số assertion kiểm thử (-{removed}/+{added})")
    reason = (
        f"Anti-Tamper Gate: phát hiện {'; '.join(parts)} nhưng {detail} "
        "Cần tác nhân thẩm định độc lập (reviewer/critic/clinical-safety-reviewer) xác nhận trước khi dừng."
    )
    return TamperReport(sensitive, removed, added, True, False, reason)


def check_repo_tamper(repo: Path, *, current_fingerprint: str | None = None) -> TamperReport:
    names_out = run_git(repo, ["diff", "HEAD", "--name-only"]).stdout
    untracked_out = run_git(repo, ["ls-files", "--others", "--exclude-standard"]).stdout
    changed = [line.strip() for line in (names_out + "\n" + untracked_out).splitlines() if line.strip()]
    diff_text = run_git(repo, ["diff", "HEAD", "-U0"]).stdout
    signoff = load_signoff_record(repo)
    return evaluate_diff_tamper(changed, diff_text, signoff=signoff, expected_fingerprint=current_fingerprint)


def audit_goal_backward_diff(
    diff_text: str,
    repo: Path,
    declared_artifacts: Sequence[str] = (),
) -> GoalBackwardReport:
    """Goal-Backward Anti-Stub & Reward-Hacking Audit (pure stdlib).

    Checks:
      (a) Declared artifacts exist and stay inside realpath(repo).
      (b) Added lines in production .py files do not introduce empty stubs or TODO/FIXME/STUB.
      (c) Added lines in tests/evals do not introduce skip/xfail reward-hacking markers.
    """
    real_repo = Path(os.path.realpath(repo))
    missing: list[str] = []
    for rel in declared_artifacts:
        norm = str(rel).strip()
        if not norm:
            continue
        candidate = Path(os.path.realpath(real_repo / norm))
        try:
            candidate.relative_to(real_repo)
        except ValueError:
            missing.append(f"{norm} (escapes repo root)")
            continue
        if not candidate.exists():
            missing.append(norm)

    stub_hits: list[str] = []
    reward_hits: list[str] = []
    current_file = ""
    pending_def = False

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            parts = raw_line.split()
            current_file = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else ""
            pending_def = False
            continue
        if raw_line.startswith("+++ ") or raw_line.startswith("--- ") or raw_line.startswith("@@"):
            pending_def = False
            continue
        if not raw_line.startswith("+"):
            pending_def = False
            continue

        added = raw_line[1:]
        stripped = added.strip()
        norm_file = current_file.replace("\\", "/").lstrip("./")

        if norm_file.endswith(".py") and norm_file.startswith(PROD_PREFIXES):
            if "phi-guard: allow-fixture" not in added and "fixture" not in norm_file.lower():
                if STUB_COMMENT_RE.search(added):
                    stub_hits.append(f"{norm_file}: {stripped[:100]}")
                if pending_def and STUB_BODY_RE.match(stripped):
                    stub_hits.append(f"{norm_file}: stub body `{stripped[:80]}`")
                    pending_def = False
                elif DEF_LINE_RE.match(added):
                    pending_def = True
                    after_colon = stripped.rsplit(":", 1)[-1].strip() if "):" in stripped else ""
                    if after_colon and STUB_BODY_RE.match(after_colon):
                        stub_hits.append(f"{norm_file}: inline stub `{stripped[:80]}`")
                        pending_def = False
                elif stripped and not stripped.startswith("#"):
                    pending_def = False
        elif norm_file.startswith(TEST_PREFIXES):
            if REWARD_HACK_RE.search(added):
                reward_hits.append(f"{norm_file}: {stripped[:100]}")

    reasons: list[str] = []
    if missing:
        reasons.append(f"thieu artifact da khai bao ({', '.join(missing[:5])})")
    if stub_hits:
        reasons.append(f"phat hien ma stub/TODO moi ({'; '.join(stub_hits[:3])})")
    if reward_hits:
        reasons.append(f"phat hien skip/xfail moi trong test/eval ({'; '.join(reward_hits[:3])})")

    passed = not reasons
    reason = None if passed else f"Goal-Backward Audit: {'; '.join(reasons)}."
    return GoalBackwardReport(
        missing_artifacts=tuple(missing),
        stub_hits=tuple(stub_hits),
        reward_hack_hits=tuple(reward_hits),
        passed=passed,
        reason=reason,
    )


def check_repo_goal_backward(repo: Path, declared_artifacts: Sequence[str] = ()) -> GoalBackwardReport:
    diff_text = run_git(repo, ["diff", "HEAD", "-U0"]).stdout
    return audit_goal_backward_diff(diff_text, repo, declared_artifacts=declared_artifacts)
