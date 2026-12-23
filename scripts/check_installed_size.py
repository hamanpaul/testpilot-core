"""Fail when a fresh installation of core is too large or brings more than its two dependencies.

The limit is a tenth of what core 0.4.0 needed (159,999,754 bytes).
"""
from __future__ import annotations

from importlib import metadata
from pathlib import Path
import sys

LIMIT = 15_999_975
EXPECTED = {"testpilot-core", "click", "pyyaml"}


def main(folder: str) -> int:
    size = sum(path.lstat().st_size for path in Path(folder).rglob("*") if not path.is_dir())
    names = {found.metadata["Name"].lower() for found in metadata.distributions(path=[folder])}
    print(f"{size} of {LIMIT} bytes; {', '.join(sorted(names))}")
    return int(size > LIMIT or names != EXPECTED)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
