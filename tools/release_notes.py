#!/usr/bin/env python3
"""Print the CHANGELOG.md section of one version (used by the release workflow)."""

from __future__ import annotations

from pathlib import Path
import sys


def notes(changelog: str, version: str) -> str:
    """Return the lines between '## <version>' and the next '## ' heading."""
    out: list[str] = []
    inside = False
    for line in changelog.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].split()[0].lstrip("v[").rstrip("]") == version
            continue
        if inside:
            out.append(line)
    if not inside and not out:
        raise SystemExit(f"Version {version} not found in CHANGELOG.md")
    return "\n".join(out).strip() + "\n"


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    print(notes((root / "CHANGELOG.md").read_text(encoding="utf-8"), sys.argv[1]), end="")
