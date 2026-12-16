"""Windows UTF-8 stdio/subprocess helpers & CWE-59 symlink/junction boundary guard."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def force_utf8_stdio() -> None:
    """Force UTF-8 on stdin/stdout/stderr to avoid silent cp1252 corruption on Windows Python <=3.14."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def is_within_real_root(root: Path, candidate: Path) -> tuple[bool, str | None]:
    """CWE-59 safe containment check resolving symlinks and Windows Directory Junctions via os.path.realpath."""
    real_root = Path(os.path.realpath(root))
    real_cand = Path(os.path.realpath(candidate))
    try:
        real_cand.relative_to(real_root)
        return True, None
    except ValueError:
        return (
            False,
            f"CWE59_SYMLINK_ESCAPE: đường dẫn thực `{real_cand}` vượt ngoài biên kho `{real_root}`.",
        )
