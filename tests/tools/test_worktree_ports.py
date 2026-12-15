"""Kiểm tra cấp cổng tất định cho worktree và cấu hình hook Antigravity `.agents/hooks.json`."""

from __future__ import annotations

import json
from pathlib import Path

from tools.agentctl.lifecycle import worktree_ports

ROOT = Path(__file__).resolve().parents[2]


def test_worktree_ports_tat_dinh_va_nam_trong_khoang_hop_le() -> None:
    api1, web1 = worktree_ports("API-01")
    api2, web2 = worktree_ports("API-01")
    assert (api1, web1) == (api2, web2)
    assert 8001 <= api1 <= 8099
    assert 3001 <= web1 <= 3099
    assert worktree_ports("UI-02") != (api1, web1)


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
