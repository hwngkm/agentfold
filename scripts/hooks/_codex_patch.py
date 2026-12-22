"""Đọc bản vá `apply_patch` đúng như Codex đọc, dùng chung cho các lưới canh.

Luật lấy từ `codex-rs/apply-patch/src/streaming_parser.rs`: ngoài phần Update, dấu cách hai bên tiêu đề bị bỏ;
trong phần Update chỉ dấu cách bên phải bị bỏ, nên dòng thụt vào là nội dung tệp. Đọc khác Codex thì một bản vá ghi
được vào tệp mà lưới canh không thấy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

BEGIN = "*** Begin Patch"
_HEADER = re.compile(r"\*\*\* (Add|Update|Delete) File: (.+)")
_MOVE = re.compile(r"\*\*\* Move to: (.+)")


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
