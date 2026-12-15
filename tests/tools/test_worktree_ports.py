"""Kiểm tra cấp cổng tất định cho worktree song song."""

from __future__ import annotations

from tools.agentctl.lifecycle import worktree_ports


def test_worktree_ports_tat_dinh_va_nam_trong_khoang_hop_le() -> None:
    api1, web1 = worktree_ports("API-01")
    api2, web2 = worktree_ports("API-01")
    assert (api1, web1) == (api2, web2)
    assert 8001 <= api1 <= 8099
    assert 3001 <= web1 <= 3099
    assert worktree_ports("UI-02") != (api1, web1)
