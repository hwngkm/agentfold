"""Kiểm tra cấp cổng worktree (kể cả tránh đụng cổng) và adapter hook Antigravity."""

from __future__ import annotations

import json
from pathlib import Path

from tools.agentctl.agy_hook import normalize_payload, run_adapter
from tools.agentctl.lifecycle import worktree_ports

ROOT = Path(__file__).resolve().parents[2]


def test_worktree_ports_tat_dinh_va_tranh_dung_cong() -> None:
    api1, web1 = worktree_ports("API-01")
    api2, web2 = worktree_ports("API-01")
    assert (api1, web1) == (api2, web2)
    assert 8001 <= api1 <= 8099
    assert 3001 <= web1 <= 3099
    # Khi cong trung bi chiem boi ticket khac (vi du API-59), phai cap cong ke tiep
    alt_api, alt_web = worktree_ports("API-59", used_api_ports={api1})
    assert alt_api != api1
    assert alt_web != web1


def test_antigravity_hooks_hop_le_va_adapter_chuan_contract(capsys: object) -> None:
    hooks_file = ROOT / ".agents" / "hooks.json"
    assert hooks_file.is_file(), "thiếu .agents/hooks.json cho Antigravity"
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    cfg = data.get("agentfold-control-plane")
    assert isinstance(cfg, dict)
    for event in ("SessionStart", "PreToolUse", "PostToolUse", "Stop"):
        assert event in cfg and cfg[event], f"thiếu sự kiện {event} trong .agents/hooks.json"

    norm = normalize_payload({"toolCall": {"name": "write_file", "args": {"Path": "src/app.py"}}})
    assert norm == {"tool_input": {"file_path": "src/app.py"}}

    rc = run_adapter(
        "guard_write",
        json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "docs/design/ARCHITECTURE.md"}}}),
    )
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert captured["decision"] == "deny"
    assert "reason" in captured
