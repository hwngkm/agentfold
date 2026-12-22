"""Adapter chuyển đổi payload hook Antigravity (`toolCall.args` + JSON stdout) sang hook nội bộ của repo."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from scripts.hooks._win_safe import force_utf8_stdio

ROOT = Path(__file__).resolve().parents[2]
_PATH_KEYS = ("Path", "TargetFile", "path", "file_path", "AbsolutePath")
_MCP_NAMES = ("mcp__", "call_mcp_tool")
_CMD_KEYS = ("CommandLine", "command")
_TARGETS: dict[str, tuple[str, ...]] = {
    "guard_write": ("scripts/hooks/guard_write.py",),
    "guard_shell": ("scripts/hooks/guard_shell.py",),
    "guard_phi_egress": ("scripts/hooks/phi_egress_guard.py", "--hook"),
    "guard_calc_sandbox": ("scripts/hooks/calc_sandbox_guard.py", "--hook"),
    "guard_fhir_grounding": ("scripts/hooks/fhir_grounding_gate.py", "--hook"),
    "guard_memory": ("scripts/hooks/memory_provenance_guard.py", "--hook"),
    "post_edit": ("scripts/hooks/post_edit.py",),
    "evidence_start": ("scripts/hooks/evidence_gate.py", "start"),
    "evidence_stop": ("scripts/hooks/evidence_gate.py", "stop"),
}
_CONTENT_KEYS = (
    "Content",
    "CodeContent",
    "content",
    "ReplacementContent",
    "Replacement",
    "new_string",
    "ReplacementChunks",
    "Edits",
    "edits",
    "resource",
    "resourceType",
    "Arguments",
)


def normalize_payload(raw_data: dict[str, Any]) -> dict[str, Any]:
    """Chuyển `toolCall.args` của Antigravity thành `tool_input` chuẩn cho hook nội bộ."""
    tool_call = raw_data.get("toolCall")
    if not isinstance(tool_call, dict):
        return raw_data
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return raw_data
    tool_input: dict[str, Any] = {}
    for key in _PATH_KEYS:
        if isinstance(args.get(key), str):
            tool_input["file_path"] = args[key]
            break
    for key in _CMD_KEYS:
        if isinstance(args.get(key), str):
            tool_input["command"] = args[key]
            break
    for key in _CONTENT_KEYS:
        if key in args:
            tool_input[key] = args[key]
    if str(tool_call.get("name") or "").startswith(_MCP_NAMES):
        # Tham so cua cong cu MCP dat ten tuy y, nen luoi canh phai thay tat ca
        tool_input = {**args, **tool_input}
    return {"tool_input": tool_input}


def _emit(obj: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    return 0


def run_adapter(target: str, stdin_text: str) -> int:
    cmd_args = _TARGETS.get(target)
    if cmd_args is None:
        return _emit({"decision": "allow"} if target.startswith("guard_") else {})
    try:
        raw = json.loads(stdin_text or "{}")
    except ValueError:
        raw = {}
    raw_dict = raw if isinstance(raw, dict) else {}
    normalized = normalize_payload(raw_dict)
    tool_call = raw_dict.get("toolCall")
    tool_name = (
        (tool_call.get("name") if isinstance(tool_call, dict) else None)
        or raw_dict.get("toolName")
        or raw_dict.get("tool_name")
    )
    if isinstance(tool_name, str) and tool_name and "tool_name" not in normalized:
        normalized = {**normalized, "tool_name": tool_name}
    script_path = ROOT / cmd_args[0]
    if not script_path.is_file():
        return _emit({"decision": "allow"} if target.startswith("guard_") else {})
    res = subprocess.run(
        [sys.executable, str(script_path), *cmd_args[1:]],
        input=json.dumps(normalized, ensure_ascii=False),
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        cwd=ROOT,
        check=False,
    )
    if res.returncode == 2:
        reason = (res.stderr or res.stdout or "Bị chặn bởi lưới kiểm phạm vi agentfold.").strip()
        return _emit({"decision": "deny", "reason": reason})
    if target.startswith("guard_"):
        return _emit({"decision": "allow"})
    return _emit({})


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    target = args[0] if args else ""
    # Khong co dong nay, ly do chan chua ky tu ngoai cp1252 lam dung tien trinh va mat quyet dinh deny
    force_utf8_stdio()
    try:
        stdin_text = sys.stdin.read()
    except OSError:
        stdin_text = "{}"
    return run_adapter(target, stdin_text)


if __name__ == "__main__":
    raise SystemExit(main())
