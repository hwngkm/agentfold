"""Cổng chống sửa lén kiểm thử (Anti-Tamper Gate) cho tools/agentctl/evidence.py.

Chặn tác nhân implementer tự sửa tệp trong tests/, evals/, scripts/hooks/, docs/rules/11-*,
docs/rules/12-* hoặc giảm số lượng assertion trong tests/ để làm xanh CI mà thiếu thẻ phê duyệt
độc lập (`independent_reviewer_signoff`) từ vai trò khác với tác giả.
"""

from __future__ import annotations

import json
import re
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
