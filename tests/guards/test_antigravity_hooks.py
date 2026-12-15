"""Kiểm tra cấu hình hook Antigravity (`.agents/hooks.json`) hợp lệ và các script tham chiếu đều tồn tại."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_antigravity_hooks_hop_le_va_du_script() -> None:
    hooks_file = ROOT / ".agents" / "hooks.json"
    assert hooks_file.is_file(), "thiếu .agents/hooks.json cho Antigravity"
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    cfg = data.get("agentfold-control-plane")
    assert isinstance(cfg, dict)
    for event in ("SessionStart", "PreToolUse", "PostToolUse", "Stop"):
        assert event in cfg and cfg[event], f"thiếu sự kiện {event} trong .agents/hooks.json"
    for script_rel in (
        "scripts/hooks/guard_write.py",
        "scripts/hooks/guard_shell.py",
        "scripts/hooks/post_edit.py",
        "scripts/hooks/evidence_gate.py",
    ):
        assert (ROOT / script_rel).is_file(), f"thiếu script hook {script_rel}"
