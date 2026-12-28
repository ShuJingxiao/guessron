"""把准备好的 staging 目录打成便携 zip。"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: package_portable.py BASE_ZIP_WITHOUT_SUFFIX SOURCE_DIR")
        return 2
    base = Path(sys.argv[1]).resolve()
    source = Path(sys.argv[2]).resolve()
    if not source.is_dir():
        print(f"source directory not found: {source}")
        return 1
    output = shutil.make_archive(str(base), "zip", root_dir=str(source))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
