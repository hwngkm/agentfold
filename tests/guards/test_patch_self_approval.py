"""Tu duyet ke hoach gui bang `apply_patch` cua Codex phai bi chan nhu khi gui bang Write.

Trong ban va, dong them co dau `+` o dau, dong xoa co dau `-`, dong ngu canh co dau cach.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "hooks" / "guard_write.py"
README = ROOT / "README.md"
PLAN = "docs/work/plans/PLAN-ZZ-01.md"
REASON = "duyệt kế hoạch"


def _run(tool: str, tool_input: dict[str, Any], cwd: Path = ROOT) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}).encode("utf-8"),
        capture_output=True,
        cwd=cwd,
        check=False,
    )
    return done.returncode, done.stderr.decode("utf-8")


def _patch(*lines: str) -> dict[str, Any]:
    return {"command": "\n".join(["*** Begin Patch", *lines, "*** End Patch"])}


@pytest.mark.parametrize(
    "lines",
    [
        (f"*** Add File: {PLAN}", "+---", "+status: approved", "+---"),
        (f"*** Add File: {PLAN}", "+approved_by: R1"),
        (f"*** Update File: {PLAN}", "@@", "-status: proposed", "+status: approved"),
        ("*** Update File: docs/a.md", f"*** Move to: {PLAN}", "@@", "+status: approved"),
        ("*** Add File: docs/a.md", "+binh thuong", f"*** Add File: {PLAN}", "+status: approved"),
        (f"*** Add File: ./{PLAN}", "+  status: approved"),
    ],
)
def test_added_approval_is_blocked(lines: tuple[str, ...]) -> None:
    code, reason = _run("apply_patch", _patch(*lines))
    assert (code, REASON in reason) == (2, True), reason


def test_added_approval_is_blocked_in_every_form_of_the_command() -> None:
    patch = _patch(f"*** Add File: {PLAN}", "+status: approved")["command"]
    assert _run("Bash", {"command": f"apply_patch <<'EOF'\n{patch}\nEOF"})[0] == 2
    assert _run("apply_patch", {"command": ["apply_patch", patch]})[0] == 2
    assert _run("apply_patch", {"command": patch.replace("\n", "\r\n")})[0] == 2


def test_added_approval_is_blocked_from_a_subfolder() -> None:
    lines = ("*** Add File: ../work/plans/PLAN-ZZ-01.md", "+status: approved")
    assert _run("apply_patch", _patch(*lines), cwd=ROOT / "docs" / "rules")[0] == 2


@pytest.mark.parametrize(
    "lines",
    [
        (f"*** Add File: {PLAN}", "+status: proposed", "+approved_by: null"),
        (f"*** Add File: {PLAN}", "+Muc nay noi ve dong `status: approved`."),
    ],
)
def test_patch_without_an_approval_of_the_plan_passes(lines: tuple[str, ...]) -> None:
    assert _run("apply_patch", _patch(*lines)) == (0, "")


def test_approval_text_in_another_file_is_not_an_approval_of_the_plan() -> None:
    """Chi xet ly do: tren nhanh co phieu, tep thu hai con co the nam ngoai pham vi."""
    lines = (f"*** Add File: {PLAN}", "+status: proposed", "*** Add File: tmp_ghi_chu.md", "+status: approved")
    assert REASON not in _run("apply_patch", _patch(*lines))[1]


@pytest.mark.parametrize("line", [" status: approved", "-status: approved"])
def test_context_and_removed_lines_are_not_an_approval(line: str) -> None:
    """Tep van co the bi chan vi ly do khac (sua ke hoach co san), nhung khong phai vi tu duyet."""
    reason = _run("apply_patch", _patch(f"*** Update File: {PLAN}", "@@", line, "+ghi chu"))[1]
    assert REASON not in reason


def test_write_and_edit_keep_their_result() -> None:
    assert _run("Write", {"file_path": PLAN, "content": "status: approved\n"})[0] == 2
    assert _run("Edit", {"file_path": PLAN, "old_string": "a", "new_string": "approved_by: R1"})[0] == 2
    assert _run("Write", {"file_path": PLAN, "content": "status: proposed\n"}) == (0, "")


def test_readme_says_where_to_open_gemini() -> None:
    rows = [line for line in README.read_text(encoding="utf-8").splitlines() if line.startswith("| Gemini CLI |")]
    assert len(rows) == 1
    assert "thư mục gốc" in rows[0]
