"""Đọc bản vá `apply_patch` đúng như Codex đọc, dùng chung cho các lưới canh.

Luật lấy từ `codex-rs/apply-patch/src/streaming_parser.rs`: ngoài phần Update, dấu cách hai bên tiêu đề bị bỏ;
trong phần Update chỉ dấu cách bên phải bị bỏ, nên dòng thụt vào là nội dung tệp. Đọc khác Codex thì một bản vá ghi
được vào tệp mà lưới canh không thấy.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

BEGIN = "*** Begin Patch"
_HEADER = re.compile(r"\*\*\* (Add|Update|Delete) File: (.+)")
_MOVE = re.compile(r"\*\*\* Move to: (.+)")


_COMMAND_KEYS = ("command", "CommandLine", "cmd")
# `apply_patch <<'EOF' ... EOF` và không còn gì sau dấu kết: thân heredoc là nội dung tệp, shell không chạy nó
_HEREDOC = re.compile(r"\s*apply_patch\s+<<\s*'(\w+)'\n\*\*\* Begin Patch\n(.*?)\n\1\s*", re.DOTALL)


def shell_commands(tool_input: Mapping[str, Any]) -> list[tuple[str, list[str] | None]]:
    """Mọi lệnh trong payload, ở mọi trường và cả dạng danh sách: (chuỗi lệnh, argv nếu gửi dạng danh sách)."""
    found: list[tuple[str, list[str] | None]] = []
    for key in _COMMAND_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str):
            found.append((value, None))
        elif isinstance(value, list):
            argv = [part for part in value if isinstance(part, str)]
            found.append((" ".join(argv), argv))
    return found


def is_patch_only(tool_name: str, command: str, argv: list[str] | None) -> bool:
    """`command` chỉ là bản vá, không phần nào được shell chạy. Không chắc thì trả False để lưới kiểm như lệnh."""
    if tool_name == "apply_patch" or (argv and argv[0] == "apply_patch"):
        return True
    match = _HEREDOC.fullmatch(command)
    # Dấu kết xuất hiện sớm hơn thì phần sau nó là lệnh
    return match is not None and match[1] not in match[2].split("\n")


@dataclass(frozen=True)
class PatchSection:
    """Phần của một tệp trong bản vá: đường dẫn, tên mới nếu đổi tên, các dòng thêm vào (đã bỏ dấu `+`)."""

    path: str
    move_to: str | None
    added: str

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.path,) if self.move_to is None else (self.path, self.move_to)


def patch_sections(command: str) -> list[PatchSection]:
    """Các phần của bản vá nằm trong `command`; danh sách rỗng khi lệnh không chứa bản vá."""
    _before, marker, body = command.partition(BEGIN)
    if not marker:
        return []
    sections: list[tuple[PatchSection, list[str]]] = []
    in_update = False
    for line in body.split("\n"):
        text = line.rstrip() if in_update else line.strip()
        if header := _HEADER.fullmatch(text):
            sections.append((PatchSection(header[2], None, ""), []))
            in_update = header[1] == "Update"
        elif in_update and (move := _MOVE.fullmatch(text)):
            sections[-1] = (replace(sections[-1][0], move_to=move[1]), sections[-1][1])
        elif text in (BEGIN, "*** End Patch"):
            in_update = False
        elif line.startswith("+") and sections:
            sections[-1][1].append(line[1:].removesuffix("\r"))
    return [replace(section, added="\n".join(added)) for section, added in sections]
