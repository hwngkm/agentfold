#!/usr/bin/env python3
"""Post-extract cleanup helper for upgrade-bundle-agentfold-v2.2.zip."""

from __future__ import annotations

import shutil
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    old_dir = root / "packs" / "review-audit" / "skills" / "security-audit"
    new_dir = root / "packs" / "review-audit" / "skills" / "security-review-dispatch"
    if old_dir.exists() and new_dir.is_dir():
        shutil.rmtree(old_dir)
        print(f"Removed deprecated duplicate skill folder: {old_dir}")
    else:
        print("No deprecated security-audit folder to remove.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
