#!/usr/bin/env python3
"""Regression guard: the analyst footer must name the artifact's own palette.

NF-P4-1: the caption was frozen from ``sys.argv`` at import time, so an
adventurous HTML artifact could carry a "palet professional" footer while every
colour in the same file came from the adventurous palette. Nothing in the
existing gates compared the footer text with ``data-palette``.

This guard checks two things:
  1. every committed ``examples/preview-analyst-*.html`` names its own palette;
  2. rendering both palettes from a single neutral-argv process produces
     footers that follow the requested palette (producer behaviour).

Usage: python build/validate_footer_palette.py [--root PATH]
Exit code 0 on success, 1 on any mismatch.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FOOT_RE = re.compile(r"Signal v[\d.]+ · analyst layout · palet ([a-z]+)")
PALETTE_RE = re.compile(r'data-palette="([a-z]+)"')

RENDER_SNIPPET = r"""
import json, os, pathlib, sys
sys.argv = ["analyst.py"]            # neutral argv: no palette on the command line
sys.path.insert(0, "build")
import analyst
tmp = pathlib.Path(os.environ["FOOTER_GUARD_TMP"])
out = {}
for pal in ("professional", "adventurous"):
    target = tmp / f"preview-analyst-{pal}.html"
    analyst.render_html(target, palette=pal)
    out[pal] = str(target)
print(json.dumps(out))
"""


def check_artifacts(root: Path):
    errors, checked, lines = [], 0, 0
    for path in sorted((root / "examples").glob("preview-analyst-*.html")):
        text = path.read_text(encoding="utf-8")
        palette_match = PALETTE_RE.search(text)
        if not palette_match:
            errors.append(f"{path.name}: no data-palette attribute")
            continue
        palette = palette_match.group(1)
        found = FOOT_RE.findall(text)
        if not found:
            errors.append(f"{path.name}: no analyst footer caption found")
            continue
        checked += 1
        lines += len(found)
        wrong = [p for p in found if p != palette]
        if wrong:
            errors.append(
                f"{path.name}: footer says {sorted(set(wrong))} but "
                f"data-palette={palette} ({len(wrong)}/{len(found)} lines)")
    if checked == 0:
        errors.append("no analyst HTML artifacts found under examples/")
    return errors, checked, lines


def check_render(root: Path):
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, FOOTER_GUARD_TMP=tmp)
        proc = subprocess.run([sys.executable, "-c", RENDER_SNIPPET], cwd=root,
                              env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            return [f"fresh render failed: {proc.stderr.strip().splitlines()[-1:] or proc.returncode}"]
        try:
            paths = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return ["fresh render produced no parsable output"]
        for palette, name in paths.items():
            text = Path(name).read_text(encoding="utf-8")
            found = set(FOOT_RE.findall(text))
            if not found:
                errors.append(f"fresh {palette} render: no footer caption")
            elif found != {palette}:
                errors.append(f"fresh {palette} render: footer says {sorted(found)}")
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    errors, checked, lines = check_artifacts(root)
    errors += check_render(root)

    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1
    print(f"PASS: {checked} analyst artifacts, {lines} footer lines — "
          f"palette matches data-palette; fresh renders match (professional, adventurous)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
