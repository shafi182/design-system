#!/usr/bin/env python3
"""MR-32 guard: generated HTML must carry portable, resolvable photo refs.

Checks every generated artifact (``examples/preview-*.html``) and every frozen
fixture (``build/fixtures/**/*.html``) for:

  * any absolute ``file://`` URL (the MR-32 defect), and
  * ``<img src>`` values that are not relative, do not resolve to an existing
    file, or point outside ``examples/photos/``.

Usage: python3 build/validate_html_portability.py [--root PATH]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG_RE = re.compile(r'<img\s+src="([^"]*)"')
PHOTO_DIR = Path("examples") / "photos"


def artifacts(root: Path) -> list[Path]:
    """Generated HTML artifacts plus the frozen fixtures that mirror them."""
    return sorted(
        list((root / "examples").glob("preview-*.html"))
        + list((root / "build" / "fixtures").rglob("*.html"))
    )


def check(root: Path) -> list[str]:
    """Return a list of human-readable portability problems (empty == pass)."""
    files = artifacts(root)
    if not files:
        return [f"no HTML artifacts found under {root}"]
    photos = (root / PHOTO_DIR).resolve()
    problems: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root)
        if "file://" in text:
            problems.append(f"{rel}: absolute file:// URL present")
        for src in IMG_RE.findall(text):
            if src.startswith("/") or "://" in src:
                problems.append(f"{rel}: non-relative photo ref {src!r}")
                continue
            target = (path.parent / src).resolve()
            if not target.is_file():
                problems.append(f"{rel}: photo ref does not resolve: {src!r}")
            elif photos not in target.parents:
                problems.append(f"{rel}: photo ref escapes examples/photos/: {src!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generated HTML portability guard (MR-32)")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root to check")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    files = artifacts(root)
    problems = check(root)
    if problems:
        print(f"FAIL: {len(problems)} HTML portability problem(s):")
        for problem in problems:
            print(f"  {problem}")
        print("Photo refs must be relative to the artifact and resolve inside examples/photos/.")
        return 1
    refs = sum(len(IMG_RE.findall(p.read_text(encoding="utf-8"))) for p in files)
    print(f"PASS: {len(files)} HTML artifacts, {refs} photo refs — all relative and resolvable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
