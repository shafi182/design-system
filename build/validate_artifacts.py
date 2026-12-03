#!/usr/bin/env python3
"""M8.5 artifact validator.

Usage:
  python build/validate_artifacts.py --ts
  python build/validate_artifacts.py --office
  python build/validate_artifacts.py --pptx
  python build/validate_artifacts.py --self-test

Exit convention: 0 = pass, 1 = validation failure, 2 = usage/contract/internal error.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
DIST = REPO / "dist"
EXAMPLES = REPO / "examples"
OFFICE_DIR = DIST / "office"
TS_FILES = [
    DIST / "ts" / "tokens.ts",
    DIST / "ts" / "tokens-consulting.ts",
    DIST / "ts" / "tokens-adventurous.ts",
]
OFFICE_FILES = [
    OFFICE_DIR / "theme-scheme.xml",
    OFFICE_DIR / "theme-scheme-consulting.xml",
    OFFICE_DIR / "theme-scheme-adventurous.xml",
]
#: Office artifact file name -> the document type whose light cell generates it.
#: ``theme-scheme.xml`` is the professional theme; it must be validated against
#: the professional cell, not against whichever document type happens to be
#: listed first (P3 D-1: professional and consulting share every Office slot, so
#: a wrong mapping still passed and hid the mistake).
OFFICE_DOC_TYPES = {
    "theme-scheme.xml": "professional",
    "theme-scheme-consulting.xml": "consulting",
    "theme-scheme-adventurous.xml": "adventurous",
}
PPTX_FILES = [
    "analyst-professional.pptx", "analyst-adventurous.pptx",
    "atlas-professional.pptx", "atlas-adventurous.pptx",
    "pitch-deck-professional.pptx", "pitch-deck-adventurous.pptx",
]
PPTX_INVENTORY = {
    "analyst-professional.pptx": (5, 461, 11, 4),
    "analyst-adventurous.pptx": (5, 461, 11, 4),
    "atlas-professional.pptx": (20, 1055, 0, 0),
    "atlas-adventurous.pptx": (20, 1055, 0, 0),
    "pitch-deck-professional.pptx": (9, 172, 1, 3),
    "pitch-deck-adventurous.pptx": (9, 172, 1, 3),
}
OFFICE_SLOTS = ["dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3",
                "accent4", "accent5", "accent6", "hlink", "folHlink"]
OFFICE_TOKENS = {
    "dk1": "text.primary", "lt1": "surface.raised", "dk2": "brand.active",
    "lt2": "surface.base", "accent1": "brand.primary", "accent2": "brand.hover",
    "accent3": "status.success", "accent4": "status.warning",
    "accent5": "status.danger", "accent6": "color.sage.500",
    "hlink": "text.link", "folHlink": "color.olive.500",
}
TS_GUARD = ("Unknown compiler option", "requires a value", "Argument for '--")
TS_DIAG = re.compile(r"error TS[0-9]{4}:")


def _localname(tag) -> str:
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _ci() -> bool:
    return os.environ.get("CI", "").lower() in ("1", "true", "yes")


def _exc_text(exc) -> str:
    """Describe an exception without trusting its __str__ implementation."""
    try:
        return str(exc)
    except Exception:
        return type(exc).__name__


def _stdout_diag(message) -> bool:
    """Write directly to stdout, returning False instead of raising."""
    try:
        sys.stdout.write(f"{message}\n")
        return True
    except Exception:
        return False


def _diag(message) -> bool:
    """Write a diagnostic, falling back to stdout if stderr is broken.

    Returns True only when stderr accepted the message.  Never raises, and
    never retries stderr after a failed write (which would recurse on a
    broken stream).
    """
    try:
        sys.stderr.write(f"{message}\n")
        return True
    except Exception:
        _stdout_diag(message)
        return False


# ---------------------------------------------------------------- tokens
class _TokenDataError(Exception):
    """Controlled failure while reading or parsing resolved token data."""


def _token_data():
    path = DIST / "json" / "tokens.resolved.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise _TokenDataError(f"token data missing: {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _TokenDataError(f"token data unreadable: {_exc_text(exc)}") from None


def _walk_colors(obj):
    if isinstance(obj, str):
        m = re.fullmatch(r"#?([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", obj.strip())
        if m:
            yield m.group(1).upper()
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _walk_colors(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _walk_colors(value)


def _walk_color_variants(obj):
    """Yield the RGBA form of every colour string, alpha normalised to 8 digits.

    A 6-digit value counts as its fully opaque variant (``#RRGGBBFF``): the
    token language has no "unspecified alpha" state, so an omitted alpha and an
    explicit ``FF`` denote the same colour and must not be counted twice.
    8-digit values keep their alpha byte, so ``#142C3614`` and ``#142C361F``
    are two distinct variants of the single RGB colour ``#142C36``.
    """
    if isinstance(obj, str):
        m = re.fullmatch(r"#?([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", obj.strip())
        if m:
            yield ("#" + m.group(1) + (m.group(2) or "FF")).upper()
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _walk_color_variants(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _walk_color_variants(value)


def token_color_set(require_schema=False):
    data = _token_data()
    if require_schema:
        # Office/PPTX gates share the same required-cell contract.  The PPTX
        # gate consumes the same resolved token data, so fail it closed on an
        # incomplete schema instead of silently validating against a subset.
        _office_expected(data)
    colors = list(_walk_colors(data))
    return len(colors), set(colors)


def token_color_variants():
    """Return (occurrences, distinct RGB, distinct RGBA) for the resolved tree.

    RGB and RGBA are separate metrics (R4): the RGB set collapses alpha
    variants onto their six-digit portion, the RGBA set keeps them apart.
    Neither metric replaces the other, and neither one is derived from output.
    """
    data = _token_data()
    colors = list(_walk_colors(data))
    return len(colors), set(colors), set(_walk_color_variants(data))


def _resolved():
    return _token_data()


# ---------------------------------------------------------------- TS
def classify_ts(returncode, stdout, stderr):
    text = (stdout or "") + "\n" + (stderr or "")
    has_diag = bool(TS_DIAG.search(text))
    guard = any(g in text for g in TS_GUARD)
    if returncode == 0 and not has_diag:
        return 0
    if returncode == 2 and has_diag and not guard:
        return 1
    return 2


def _classify_ts_safe(returncode, stdout, stderr):
    try:
        return classify_ts(returncode, stdout, stderr)
    except Exception as exc:  # uncaught internal exception is an internal error
        _diag(f"TypeScript classifier internal error: {_exc_text(exc)}")
        return 2


def _ts_launch_status(exc, ci=None):
    if ci is None:
        ci = _ci()
    stderr_ok = _diag(f"TypeScript compiler could not be reached: {_exc_text(exc)}")
    if ci:
        if stderr_ok:
            _diag("CI launch/tooling failure: failing non-zero.")
        else:
            _stdout_diag("CI launch/tooling failure: exit 2 (stderr unavailable).")
        return 2
    if stderr_ok:
        _diag(
            "WARNING: local TypeScript tooling unavailable; exit 0 (E-1 local exception)."
        )
        return 0
    # stderr is broken: the local E-1 exception still applies, but the exit
    # status is 2 because the diagnostic could not be delivered to stderr.
    _stdout_diag(
        "WARNING: local TypeScript tooling unavailable; exit 2 (stderr unavailable)."
    )
    return 2


def run_ts(runner=None, ci=None):
    if runner is None:
        runner = subprocess.run
    if ci is None:
        ci = _ci()
    for path in TS_FILES:
        if not path.exists():
            _diag(f"missing artifact: {path}")
            return 1
    cmd = ["npx", "--yes", "--package", "typescript@5", "tsc", "--noEmit"]
    cmd += [str(path.relative_to(REPO)) for path in TS_FILES]
    try:
        proc = runner(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        # E-1 applies only to a positively identified compiler launch/tooling
        # failure raised by the launch call itself; status-based outcomes and
        # classifier/internal failures never reach this path.
        return _ts_launch_status(exc, ci=ci)
    except Exception as exc:
        _diag(f"TypeScript invocation error: {_exc_text(exc)}")
        return 2
    try:
        stdout = proc.stdout
        stderr = proc.stderr
        returncode = proc.returncode
    except Exception as exc:
        _diag(f"TypeScript compiler result is unreadable: {_exc_text(exc)}")
        return 2
    if not isinstance(stdout, str) or not isinstance(stderr, str):
        _diag("TypeScript compiler produced non-text output; failing closed.")
        return 2
    try:
        sys.stdout.write(stdout)
        sys.stderr.write(stderr)
    except Exception as exc:
        _diag(f"TypeScript output could not be written: {_exc_text(exc)}")
        return 2
    status = _classify_ts_safe(returncode, stdout, stderr)
    if status == 0:
        names = ", ".join(str(path.relative_to(REPO)) for path in TS_FILES)
        print(f"TypeScript validation: PASS ({len(TS_FILES)} files): {names}")
    elif status == 1:
        _diag("TypeScript validation FAILED (classified defect).")
    elif status == 2:
        _diag("TypeScript validation ERROR (invocation/configuration/internal).")
    return status


# ---------------------------------------------------------------- office
def _office_expected(tokens=None):
    if tokens is None:
        tokens = _resolved()
    if not isinstance(tokens, dict):
        raise _TokenDataError("resolved token data invalid: root must be an object")
    out = {}
    for palette, key in (("professional", "professional.light"),
                         ("adventurous", "adventurous.light"),
                         ("consulting", "consulting.light")):
        if key not in tokens:
            raise _TokenDataError(f"resolved token cell missing: {key}")
        cell = tokens[key]
        if not isinstance(cell, dict):
            raise _TokenDataError(
                f"resolved token cell invalid: {key} (expected object)"
            )
        values = {}
        for slot, token in OFFICE_TOKENS.items():
            if token not in cell:
                raise _TokenDataError(f"resolved token missing: {key}:{token}")
            raw = cell[token]
            if not isinstance(raw, str):
                raise _TokenDataError(
                    f"resolved token invalid: {key}:{token} (expected string)"
                )
            match = re.fullmatch(r"#?([0-9A-Fa-f]{6})", raw.strip())
            if not match:
                raise _TokenDataError(
                    f"resolved token invalid: {key}:{token} [a:{slot}] "
                    "(expected 6-digit hex)"
                )
            values[slot] = match.group(1).upper()
        out[palette] = values
    return out


def _office_find(parent, name):
    for child in parent:
        if _localname(child.tag) == name:
            return child
    return None


def _validate_office_bytes(name, raw, expected):
    if raw.lstrip().startswith(b"<?xml"):
        _diag(f"{name}: unexpected XML declaration")
        return 1
    if b"xmlns" in raw:
        _diag(f"{name}: unexpected xmlns binding")
        return 1
    if raw.count(b"<a:clrScheme") != 1 or raw.count(b"<a:fontScheme") != 1:
        _diag(f"{name}: expected exactly one clrScheme and one fontScheme top-level element")
        return 1
    wrapped = (b'<root xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
               + raw + b"</root>")
    try:
        root = ET.fromstring(wrapped)
    except ET.ParseError as exc:
        _diag(f"{name}: parse error: {_exc_text(exc)}")
        return 2
    children = [c for c in root if isinstance(c.tag, str)]
    if len(children) != 2:
        _diag(f"{name}: expected 2 top-level elements, got {len(children)}")
        return 1
    if _localname(children[0].tag) != "clrScheme" or _localname(children[1].tag) != "fontScheme":
        _diag(f"{name}: top-level order must be clrScheme, fontScheme")
        return 1
    clr, font = children
    slots = [_localname(c.tag) for c in clr]
    if slots != OFFICE_SLOTS:
        _diag(f"{name}: clrScheme slots {slots} != {OFFICE_SLOTS}")
        return 1
    if any(_localname(c.tag) == "sysClr" for c in clr.iter()):
        _diag(f"{name}: sysClr not allowed")
        return 1
    for child in clr:
        slot = _localname(child.tag)
        srgb = [x for x in child if _localname(x.tag) == "srgbClr"]
        if len(srgb) != 1:
            _diag(f"{name}: slot {slot} must have exactly one srgbClr")
            return 1
        val = srgb[0].get("val", "")
        if not re.fullmatch(r"[0-9A-F]{6}", val):
            _diag(f"{name}: slot {slot} val {val!r} not 6 uppercase hex")
            return 1
        if val != expected[slot]:
            _diag(f"{name}: slot {slot} expected {expected[slot]}, got {val}")
            return 1
    for label in ("majorFont", "minorFont"):
        node = _office_find(font, label)
        if node is None:
            _diag(f"{name}: missing {label}")
            return 1
        latin = _office_find(node, "latin")
        if latin is None or latin.get("typeface") != "Manrope":
            _diag(f"{name}: {label}/latin typeface must be Manrope")
            return 1
        for tag in ("ea", "cs"):
            el = _office_find(node, tag)
            if el is None or el.get("typeface", None) != "" or (el.text or "").strip():
                _diag(f"{name}: {label}/{tag} must be empty")
                return 1
    return 0


def run_office():
    for path in OFFICE_FILES:
        if not path.exists():
            _diag(f"missing: {path}")
            return 2
    try:
        expected = _office_expected()
    except _TokenDataError as exc:
        _diag(f"Office XML validation error: {exc}")
        return 2
    for path in OFFICE_FILES:
        doc_type = OFFICE_DOC_TYPES.get(path.name)
        if doc_type is None:
            _diag(f"{path.name}: no document-type mapping in OFFICE_DOC_TYPES")
            return 2
        exp = expected[doc_type]
        try:
            raw = path.read_bytes()
        except OSError as exc:
            _diag(f"{path.name}: read error: {_exc_text(exc)}")
            return 2
        status = _validate_office_bytes(path.name, raw, exp)
        if status != 0:
            return status
    print("Office XML validation: PASS (3 files)")
    return 0


# ---------------------------------------------------------------- pptx
def _sha256_file(path) -> str:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception as exc:
        return f"unavailable ({_exc_text(exc)})"


def _collect_fills(shapes, color_set, mso_fill, mso_color_type, slide_no=None):
    fills = 0
    skipped = 0
    errors = []
    for shape in shapes:
        label = getattr(shape, "name", type(shape).__name__)
        try:
            fill = shape.fill
        except AttributeError:
            skipped += 1
            continue
        try:
            if fill.type != mso_fill.SOLID:
                continue
            fore = fill.fore_color
            if getattr(fore, "type", None) != mso_color_type.RGB:
                errors.append(f"slide {slide_no} shape {label!r}: solid fill is not RGB")
                continue
            rgb = fore.rgb
            if rgb is None:
                errors.append(f"slide {slide_no} shape {label!r}: solid fill has no RGB")
                continue
            value = str(rgb).lstrip("#").upper()
            if value not in color_set:
                errors.append(f"slide {slide_no} shape {label!r}: fill #{value} not in token set")
                continue
            fills += 1
        except AttributeError as exc:
            # Only the shape.fill accessor is skippable; an incomplete solid-fill
            # object is a validation error, not a shape without a fill API.
            errors.append(f"slide {slide_no} shape {label!r}: fill API incomplete: {exc}")
    return fills, skipped, errors


def _pptx_nonempty(name, fills_found):
    if fills_found == 0:
        _diag(f"{name}: fills_found == 0 (non-empty assertion failed)")
        return 1
    return 0


def _validate_pptx_path(path, name, color_set, Presentation, mso_fill,
                        mso_color_type, mso_shape_type):
    try:
        prs = Presentation(str(path))
    except Exception as exc:
        _diag(f"{name}: cannot open/parse presentation: {_exc_text(exc)}")
        return 1
    slides = len(prs.slides)
    shapes = sum(len(slide.shapes) for slide in prs.slides)
    charts = sum(1 for slide in prs.slides for sh in slide.shapes if sh.has_chart)
    pictures = sum(1 for slide in prs.slides for sh in slide.shapes
                   if sh.shape_type == mso_shape_type.PICTURE)
    want = PPTX_INVENTORY[name]
    if (slides, shapes, charts, pictures) != want:
        _diag(f"{name}: counts slides={slides}/{want[0]} shapes={shapes}/{want[1]} "
              f"charts={charts}/{want[2]} pictures={pictures}/{want[3]} "
              f"sha256={_sha256_file(path)}")
        return 1
    for index, slide in enumerate(prs.slides, 1):
        if len(slide.shapes) == 0:
            _diag(f"{name}: slide {index} has no shapes")
            return 1
        has_text = False
        for sh in slide.shapes:
            try:
                tf = sh.text_frame
            except AttributeError:
                continue
            if tf is not None and tf.text.strip():
                has_text = True
                break
        if not has_text:
            _diag(f"{name}: slide {index} has no non-empty text frame")
            return 1
        for sh in slide.shapes:
            if not (sh.width and sh.height and sh.width > 0 and sh.height > 0):
                _diag(f"{name}: slide {index} shape {getattr(sh, 'name', '?')!r} is degenerate")
                return 1
    fills_found = 0
    skipped_total = 0
    all_errors = []
    for index, slide in enumerate(prs.slides, 1):
        fills, skipped, errors = _collect_fills(
            slide.shapes, color_set, mso_fill, mso_color_type, index)
        fills_found += fills
        skipped_total += skipped
        all_errors.extend(errors)
    if all_errors:
        for error in all_errors[:10]:
            _diag(f"{name}: {error}")
        return 1
    if _pptx_nonempty(name, fills_found) != 0:
        return 1
    print(f"{name}: slides={slides} shapes={shapes} charts={charts} pictures={pictures} "
          f"fills={fills_found} skipped_no_fill_api={skipped_total} PASS")
    return 0


def run_pptx():
    try:
        from pptx import Presentation
        from pptx.enum.dml import MSO_FILL, MSO_COLOR_TYPE
        from pptx.enum.shapes import MSO_SHAPE_TYPE
    except Exception as exc:
        _diag(f"python-pptx unavailable: {_exc_text(exc)}")
        return 2
    try:
        occurrences, color_set = token_color_set(require_schema=True)
    except _TokenDataError as exc:
        _diag(f"PPTX shape-model validation error: {exc}")
        return 2
    for name in PPTX_FILES:
        path = EXAMPLES / name
        if not path.exists():
            _diag(f"missing: {path}")
            return 2
        status = _validate_pptx_path(path, name, color_set, Presentation,
                                     MSO_FILL, MSO_COLOR_TYPE, MSO_SHAPE_TYPE)
        if status != 0:
            return status
    print(f"PPTX shape-model validation: PASS (6 decks); "
          f"token_colors={len(color_set)} occurrences={occurrences}")
    return 0


# ---------------------------------------------------------------- self-test
def _self_test_ts():
    class _Proc:
        def __init__(self, returncode, stdout: object = "", stderr: object = ""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    expected_cmd = ["npx", "--yes", "--package", "typescript@5", "tsc", "--noEmit"]
    expected_cmd += [str(path.relative_to(REPO)) for path in TS_FILES]

    def _run(proc=None, exc=None, ci=False):
        seen = {}

        def runner(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["kwargs"] = kwargs
            if exc is not None:
                raise exc
            return proc

        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = run_ts(runner=runner, ci=ci)
        assert seen.get("cmd") == expected_cmd, f"unexpected command: {seen.get('cmd')}"
        assert seen.get("kwargs") == {
            "cwd": str(REPO), "capture_output": True, "text": True, "timeout": 120,
        }, seen
        return status, out.getvalue(), err.getvalue()

    # Required transcript 1/5: TS2322 defect -> 1.
    for ci in (False, True):
        status, out, err = _run(_Proc(
            2, "c1.ts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"),
            ci=ci)
        assert status == 1, f"TS2322 ci={ci}: got {status}, want 1"
        assert "error TS2322" in out, "TS2322 diagnostic was not printed"
        assert "FAILED (classified defect)" in err, "TS2322 failure message missing"

    # Required transcript 2/5: TS5023 usage/configuration -> 2.
    for ci in (False, True):
        status, out, err = _run(_Proc(
            1, "error TS5023: Unknown compiler option '--bogus-flag'.\n"), ci=ci)
        assert status == 2, f"TS5023 ci={ci}: got {status}, want 2"
        assert "error TS5023" in out, "TS5023 diagnostic was not printed"
        assert "ERROR (invocation/configuration/internal)" in err, "TS5023 error message missing"

    # Required transcript 3/5: launch/tooling failure -> local 0 / CI 2.
    for exc in (FileNotFoundError("npx absent"), OSError("npx launch failed"),
                subprocess.TimeoutExpired("npx", 120)):
        status, _, err = _run(exc=exc, ci=False)
        assert status == 0, f"local launch {type(exc).__name__}: got {status}, want 0"
        assert "WARNING: local TypeScript tooling unavailable" in err, \
            f"local E-1 warning missing for {type(exc).__name__}"
        status, _, err = _run(exc=exc, ci=True)
        assert status == 2, f"CI launch {type(exc).__name__}: got {status}, want 2"
        assert "CI launch/tooling failure" in err, \
            f"CI launch diagnostic missing for {type(exc).__name__}"

    # Required transcript 4/5: internal classifier exception -> 2.
    class _BadRC:
        def __eq__(self, other):
            raise RuntimeError("injected unreadable return status")

    for ci in (False, True):
        status, _, err = _run(_Proc(_BadRC(), "", ""), ci=ci)
        assert status == 2, f"internal exception ci={ci}: got {status}, want 2"
        assert "classifier internal error" in err, "internal exception diagnostic missing"
        assert "ERROR (invocation/configuration/internal)" in err, "internal error message missing"

    # Required transcript 5/5: TS6053 missing input file -> 1.
    for ci in (False, True):
        status, out, err = _run(_Proc(
            2, "error TS6053: File 'missing.ts' not found.\n"), ci=ci)
        assert status == 1, f"TS6053 ci={ci}: got {status}, want 1"
        assert "error TS6053" in out, "TS6053 diagnostic was not printed"
        assert "FAILED (classified defect)" in err, "TS6053 failure message missing"

    # F-01 fail-closed probes: unexpected status and malformed output/status.
    for ci in (False, True):
        status, _, err = _run(_Proc(3, "", ""), ci=ci)
        assert status == 2, f"unexpected status ci={ci}: got {status}, want 2"
        assert "ERROR (invocation/configuration/internal)" in err, "unexpected status message missing"

        status, _, err = _run(_Proc(2, object(), ""), ci=ci)
        assert status == 2, f"malformed stdout ci={ci}: got {status}, want 2"
        assert "non-text output" in err, "malformed stdout diagnostic missing"

        status, _, err = _run(_Proc(2, "", object()), ci=ci)
        assert status == 2, f"malformed stderr ci={ci}: got {status}, want 2"
        assert "non-text output" in err, "malformed stderr diagnostic missing"

    # E-1 must not cover a non-launch exception class.
    for exc in (RuntimeError("tooling failure"), ValueError("tooling failure")):
        status, _, err = _run(exc=exc, ci=False)
        assert status == 2, f"{type(exc).__name__}: got {status}, want 2"
        assert "invocation error" in err, f"{type(exc).__name__} diagnostic missing"

    # Helper-level assertions retained for the classifier's clean/guard edges.
    assert classify_ts(0, "", "") == 0, "clean classification must be 0"
    assert classify_ts(0, "error TS2322: x", "") == 2, "exit 0 with diagnostic must fail closed"
    assert classify_ts(2, "error TS5023: Unknown compiler option '--x'.", "") == 2, "guard"
    with contextlib.redirect_stderr(io.StringIO()):
        assert _ts_launch_status(FileNotFoundError("npx absent"), ci=False) == 0, \
            "local E-1 must be 0"
        assert _ts_launch_status(FileNotFoundError("npx absent"), ci=True) == 2, \
            "CI launch must fail"


def _synthetic_office(expected):
    slots = "".join(
        f'<a:{slot}><a:srgbClr val="{expected[slot]}"/></a:{slot}>'
        for slot in OFFICE_SLOTS)
    fonts = "".join(
        f'<a:{label}><a:latin typeface="Manrope"/><a:ea typeface=""/>'
        f'<a:cs typeface=""/></a:{label}>' for label in ("majorFont", "minorFont"))
    return (f'<!-- synthetic --><a:clrScheme name="Signal">{slots}</a:clrScheme>'
            f'<a:fontScheme name="Signal">{fonts}</a:fontScheme>').encode()


def _self_test_office():
    # The mapping is the contract that keeps the professional theme from being
    # validated as another document type (P3 D-1). Drift here must fail loudly.
    assert set(OFFICE_DOC_TYPES) == {"theme-scheme.xml", "theme-scheme-consulting.xml",
                                     "theme-scheme-adventurous.xml"}, \
        f"OFFICE_DOC_TYPES drift: {sorted(OFFICE_DOC_TYPES)}"
    assert OFFICE_DOC_TYPES["theme-scheme.xml"] == "professional", \
        "default Office theme must map to the professional document type"
    expected = _office_expected()["consulting"]
    good = _synthetic_office(expected)
    assert _validate_office_bytes("synthetic.xml", good, expected) == 0

    def rejected(raw, label):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            got = _validate_office_bytes("synthetic.xml", raw, expected)
        assert got == 1, f"office {label}: got {got}, want 1"
        assert buf.getvalue().strip(), f"office {label}: no diagnostic emitted"

    # OX-1: swap accent1 and accent2.
    bad = dict(expected)
    bad["accent1"], bad["accent2"] = bad["accent2"], bad["accent1"]
    rejected(_synthetic_office(bad), "OX-1")
    # OX-2: delete accent6.
    raw = _synthetic_office(expected).replace(
        f'<a:accent6><a:srgbClr val="{expected["accent6"]}"/></a:accent6>'.encode(), b"")
    rejected(raw, "OX-2")
    # OX-3: lowercase one value.
    bad = dict(expected)
    bad["accent1"] = bad["accent1"].lower()
    rejected(_synthetic_office(bad), "OX-3")
    # OX-4: wrong typeface.
    raw = _synthetic_office(expected).replace(b'majorFont><a:latin typeface="Manrope"',
                                              b'majorFont><a:latin typeface="Arial"')
    rejected(raw, "OX-4")
    # OX-5: remove clrScheme entirely.
    raw = b'<a:fontScheme name="Signal"><a:majorFont><a:latin typeface="Manrope"/>' \
          b'<a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont>' \
          b'<a:latin typeface="Manrope"/><a:ea typeface=""/><a:cs typeface=""/>' \
          b'</a:minorFont></a:fontScheme>'
    rejected(raw, "OX-5")


def _self_test_pptx():
    from pptx.enum.dml import MSO_FILL, MSO_COLOR_TYPE

    class _Fore:
        type = MSO_COLOR_TYPE.RGB
        rgb = "24545A"

    class _Fill:
        type = MSO_FILL.SOLID
        fore_color = _Fore()

    class _Good:
        name = "good"
        fill = _Fill()

    class _Bad:
        name = "bad"
        @property
        def fill(self):
            raise AttributeError("no fill API")

    fills, skipped, errors = _collect_fills([_Good(), _Bad()], {"24545A"},
                                            MSO_FILL, MSO_COLOR_TYPE, 1)
    assert (fills, skipped, errors) == (1, 1, []), (fills, skipped, errors)
    fills, skipped, errors = _collect_fills([_Bad()], {"24545A"},
                                            MSO_FILL, MSO_COLOR_TYPE, 1)
    assert (fills, skipped) == (0, 1), (fills, skipped)
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        assert _pptx_nonempty("synthetic.pptx", fills) == 1, "zero fills must fail non-empty"
    assert "fills_found == 0" in buf.getvalue(), "non-empty diagnostic missing"
    assert _pptx_nonempty("synthetic.pptx", 1) == 0, "one fill must satisfy non-empty"
    class _OffColor(_Good):
        name = "off-color"
    _OffColor.fill = _Fill()
    _OffColor.fill.fore_color = type("_Fore2", (), {
        "type": MSO_COLOR_TYPE.RGB, "rgb": "123456"})()
    _, _, errors = _collect_fills([_OffColor()], {"24545A"},
                                  MSO_FILL, MSO_COLOR_TYPE, 1)
    assert errors, "off-set fill must be reported"


def _self_test_pptx_entrypoint():
    from pptx.enum.dml import MSO_FILL, MSO_COLOR_TYPE
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    class _TextFrame:
        text = "x"

    class _Shape:
        width = 1
        height = 1
        name = "shape"

        def __init__(self, kind="text"):
            self.has_chart = kind == "chart"
            self.shape_type = (MSO_SHAPE_TYPE.PICTURE if kind == "picture"
                               else MSO_SHAPE_TYPE.AUTO_SHAPE)

        @property
        def fill(self):
            raise AttributeError("no fill API")

        @property
        def text_frame(self):
            return _TextFrame()

    class _Slide:
        def __init__(self, shapes):
            self.shapes = shapes

    class _Presentation:
        def __init__(self, slides):
            self.slides = slides

    def presentation(slides, shapes, charts, pictures):
        flat = [_Shape("chart") for _ in range(charts)]
        flat += [_Shape("picture") for _ in range(pictures)]
        flat += [_Shape() for _ in range(shapes - charts - pictures)]
        buckets = [[] for _ in range(slides)]
        for index, shape in enumerate(flat):
            buckets[index % slides].append(shape)
        return _Presentation([_Slide(bucket) for bucket in buckets])

    def validate(path, factory):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            status = _validate_pptx_path(
                path, "analyst-professional.pptx", {"24545A"},
                factory, MSO_FILL, MSO_COLOR_TYPE, MSO_SHAPE_TYPE)
        return status, buf.getvalue()

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "analyst-professional.pptx"
        payload = b"synthetic baseline mismatch"
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        status, err = validate(path, lambda _path: presentation(4, 341, 11, 4))
        assert status == 1, f"pptx count mismatch: got {status}, want 1"
        assert "counts slides=4/5" in err, "pptx count diagnostic missing"
        assert "shapes=341/461" in err, "pptx shape diagnostic missing"
        assert f"sha256={digest}" in err, "pptx baseline sha256 missing"

        missing = Path(tmp) / "missing-baseline.pptx"
        status, err = validate(missing, lambda _path: presentation(4, 341, 11, 4))
        assert status == 1, f"pptx missing hash file: got {status}, want 1"
        assert "counts slides=4/5" in err, "pptx mismatch diagnostic suppressed"
        assert "sha256=unavailable" in err, "pptx hash read failure not reported safely"

        status, err = validate(path, lambda _path: presentation(5, 461, 11, 4))
        assert status == 1, f"pptx zero fills: got {status}, want 1"
        assert "fills_found == 0" in err, "pptx non-empty diagnostic missing"

        def _broken(_path):
            raise RuntimeError("synthetic package failure")

        status, err = validate(path, _broken)
        assert status == 1, f"pptx open failure: got {status}, want 1"
        assert "cannot open/parse presentation" in err, "pptx open diagnostic missing"


def _self_test_error_paths():
    """Focused controls for the M8.5 error-path hardening."""

    def capture(fn):
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = fn()
        except Exception as exc:
            raise AssertionError(
                f"{fn.__name__}: uncaught {type(exc).__name__}: {exc}"
            ) from exc
        return status, out.getvalue(), err.getvalue()

    def assert_controlled(label, fn, needle):
        status, out, err = capture(fn)
        assert status == 2, f"{label}: got {status}, want 2"
        assert needle in err, f"{label}: missing {needle!r} in stderr={err!r}"
        assert "Traceback" not in err, f"{label}: uncontrolled traceback in stderr"
        assert "PASS" not in out, f"{label}: reported success on stdout"

    old = (globals()["DIST"], globals()["OFFICE_FILES"], globals()["PPTX_FILES"],
           globals()["EXAMPLES"])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            dist = tmp / "dist"
            json_dir = dist / "json"
            json_dir.mkdir(parents=True)
            office_dir = tmp / "office"
            office_dir.mkdir()
            office_files = [
                office_dir / "theme-scheme.xml",
                office_dir / "theme-scheme-consulting.xml",
                office_dir / "theme-scheme-adventurous.xml",
            ]
            for path in office_files:
                path.write_bytes(b"")

            globals()["DIST"] = dist
            globals()["OFFICE_FILES"] = office_files
            globals()["PPTX_FILES"] = []
            token_path = json_dir / "tokens.resolved.json"

            def set_token(mode):
                if token_path.is_dir():
                    token_path.rmdir()
                elif token_path.exists():
                    token_path.unlink()
                if mode == "malformed":
                    token_path.write_text("{not json", encoding="utf-8")
                elif mode == "unreadable":
                    token_path.mkdir()

            for mode in ("missing", "malformed", "unreadable"):
                set_token(mode)
                assert_controlled(f"office {mode} token JSON", run_office, "token data ")
                assert_controlled(f"pptx {mode} token JSON", run_pptx, "token data ")

            payload = {
                key: {token: "#24545A" for token in OFFICE_TOKENS.values()}
                for key in ("professional.light", "consulting.light", "adventurous.light")
            }
            set_token("missing")
            token_path.write_text(json.dumps(payload), encoding="utf-8")

            class _Unreadable:
                name = "theme-scheme.xml"

                def exists(self):
                    return True

                def read_bytes(self):
                    raise PermissionError(13, "Permission denied", self.name)

            globals()["OFFICE_FILES"] = [_Unreadable()]
            assert_controlled("office unreadable XML", run_office, "read error")

            class _BrokenStderr(io.StringIO):
                def write(self, _text):
                    raise OSError("stderr write failed")

            class _Proc:
                returncode = 2
                stdout = "error TS2322: synthetic\n"
                stderr = ""

            def runner(_cmd, **_kwargs):
                return _Proc()

            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(_BrokenStderr()):
                    status = run_ts(runner=runner, ci=False)
            except Exception as exc:
                raise AssertionError(
                    f"ts stderr write: uncaught {type(exc).__name__}: {exc}"
                ) from exc
            text = out.getvalue()
            assert status == 2, f"ts stderr write: got {status}, want 2"
            assert "TypeScript output could not be written" in text, \
                "ts stderr write: controlled diagnostic missing"
            assert "error TS2322" in text, "ts stderr write: original output masked"
            assert "Traceback" not in text, "ts stderr write: uncontrolled traceback"

            def launch_runner(_cmd, **_kwargs):
                raise FileNotFoundError("npx absent")

            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(_BrokenStderr()):
                    status = run_ts(runner=launch_runner, ci=False)
            except Exception as exc:
                raise AssertionError(
                    f"ts broken stderr launch: uncaught {type(exc).__name__}: {exc}"
                ) from exc
            text = out.getvalue()
            assert status == 2, f"ts broken stderr launch: got {status}, want 2"
            assert "TypeScript compiler could not be reached: npx absent" in text, \
                "ts broken stderr launch: original failure masked"
            assert "Traceback" not in text, \
                "ts broken stderr launch: uncontrolled traceback"
            assert "exit 0" not in text, \
                "ts broken stderr launch: false exit-0 wording"
            assert "exit 2" in text, \
                "ts broken stderr launch: accurate exit-2 wording missing"

            class _BrokenStdout(io.StringIO):
                def write(self, _text):
                    raise OSError("stdout write failed")

            try:
                with contextlib.redirect_stdout(_BrokenStdout()), \
                        contextlib.redirect_stderr(_BrokenStderr()):
                    status = run_ts(runner=launch_runner, ci=False)
            except Exception as exc:
                raise AssertionError(
                    f"ts both streams broken: uncaught {type(exc).__name__}: {exc}"
                ) from exc
            assert status == 2, f"ts both streams broken: got {status}, want 2"

            # F2: syntactically valid but structurally incomplete token data.
            semantic = {slot: f"{i:06X}" for i, slot in enumerate(OFFICE_SLOTS, 1)}
            valid_payload = {
                key: {token: "#" + semantic[slot]
                      for slot, token in OFFICE_TOKENS.items()}
                for key in ("professional.light", "consulting.light", "adventurous.light")
            }

            def write_tokens(data):
                set_token("missing")
                token_path.write_text(json.dumps(data), encoding="utf-8")

            def assert_token_contract(label, mutate, gate, needle):
                data = json.loads(json.dumps(valid_payload))
                mutate(data)
                write_tokens(data)
                status, out, err = capture(gate)
                assert status == 2, f"{label}: got {status}, want 2"
                assert needle in err, f"{label}: missing {needle!r} in stderr={err!r}"
                assert "Traceback" not in err, f"{label}: uncontrolled traceback"
                assert "PASS" not in out, f"{label}: reported success on stdout"

            globals()["OFFICE_FILES"] = office_files
            globals()["PPTX_FILES"] = []

            def drop_consulting_cell(data):
                data["consulting.light"].pop("text.primary")

            def drop_consulting_block(data):
                data.pop("consulting.light")

            def wrong_type(data):
                data["consulting.light"]["brand.primary"] = 123

            def invalid_hex(data):
                data["consulting.light"]["brand.primary"] = "not-hex"

            def drop_adventurous_cell(data):
                data["adventurous.light"].pop("text.primary")

            assert_token_contract(
                "office missing consulting cell", drop_consulting_cell,
                run_office, "resolved token missing: consulting.light:text.primary")
            assert_token_contract(
                "office missing consulting block", drop_consulting_block,
                run_office, "resolved token cell missing: consulting.light")
            assert_token_contract(
                "office wrong token type", wrong_type,
                run_office, "expected string")
            assert_token_contract(
                "office invalid token value", invalid_hex,
                run_office, "expected 6-digit hex")
            assert_token_contract(
                "office missing adventurous cell", drop_adventurous_cell,
                run_office, "resolved token missing: adventurous.light:text.primary")
            assert_token_contract(
                "pptx missing consulting cell", drop_consulting_cell,
                run_pptx, "resolved token missing: consulting.light:text.primary")
            assert_token_contract(
                "pptx wrong token type", wrong_type,
                run_pptx, "expected string")

            # D-1 Option A (P3): the professional Office theme is now validated
            # against the professional cell, so its absence is a hard token-data
            # error instead of a silently irrelevant one. This control used to
            # assert the opposite, which is what let the mislabelling survive.
            data = json.loads(json.dumps(valid_payload))
            data.pop("professional.light", None)
            write_tokens(data)
            status, out, err = capture(run_office)
            assert status == 2, \
                f"office professional absence: got {status}, want token-data 2"
            assert "professional.light" in err, \
                "office professional absence: not reported as required"

            # F3: production gate paths with a broken stderr.
            def capture_broken_stderr(fn):
                out = io.StringIO()
                try:
                    with contextlib.redirect_stdout(out), \
                            contextlib.redirect_stderr(_BrokenStderr()):
                        status = fn()
                except Exception as exc:
                    raise AssertionError(
                        f"{fn.__name__} broken stderr: uncaught "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
                return status, out.getvalue()

            write_tokens(valid_payload)

            missing_office = tmp / "missing-office.xml"
            globals()["OFFICE_FILES"] = [missing_office]
            status, text = capture_broken_stderr(run_office)
            assert status == 2, f"office missing broken stderr: got {status}, want 2"
            assert "missing:" in text, "office missing broken stderr: diagnostic missing"
            assert "Traceback" not in text, "office missing broken stderr: traceback"

            globals()["OFFICE_FILES"] = office_files
            swapped = dict(semantic)
            swapped["accent1"], swapped["accent2"] = swapped["accent2"], swapped["accent1"]
            office_files[0].write_bytes(_synthetic_office(swapped))
            status, text = capture_broken_stderr(run_office)
            assert status == 1, f"office semantic broken stderr: got {status}, want 1"
            assert "slot accent1 expected" in text, \
                "office semantic broken stderr: diagnostic missing"
            assert "Traceback" not in text, "office semantic broken stderr: traceback"

            examples = tmp / "examples"
            examples.mkdir()
            globals()["EXAMPLES"] = examples
            globals()["PPTX_FILES"] = ["missing-deck.pptx"]
            status, text = capture_broken_stderr(run_pptx)
            assert status == 2, f"pptx missing broken stderr: got {status}, want 2"
            assert "missing:" in text, "pptx missing broken stderr: diagnostic missing"
            assert "Traceback" not in text, "pptx missing broken stderr: traceback"

            from pptx import Presentation as _Presentation
            _Presentation().save(str(examples / "atlas-professional.pptx"))
            globals()["PPTX_FILES"] = ["atlas-professional.pptx"]
            status, text = capture_broken_stderr(run_pptx)
            assert status == 1, f"pptx inventory broken stderr: got {status}, want 1"
            assert "counts slides=" in text, \
                "pptx inventory broken stderr: diagnostic missing"
            assert "Traceback" not in text, "pptx inventory broken stderr: traceback"

            globals()["OFFICE_FILES"] = [missing_office]
            try:
                with contextlib.redirect_stdout(_BrokenStdout()), \
                        contextlib.redirect_stderr(_BrokenStderr()):
                    status = run_office()
            except Exception as exc:
                raise AssertionError(
                    f"office both streams broken: uncaught "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            assert status == 2, f"office both streams broken: got {status}, want 2"
    finally:
        (globals()["DIST"], globals()["OFFICE_FILES"], globals()["PPTX_FILES"],
         globals()["EXAMPLES"]) = old


def run_self_test():
    try:
        _self_test_ts()
        _self_test_office()
        _self_test_pptx()
        _self_test_pptx_entrypoint()
        _self_test_error_paths()
        occurrences, colors, variants = token_color_variants()
        assert occurrences > 0 and colors, "token traversal must not be vacuous"
    except _TokenDataError as exc:
        _diag(f"Self-test error: {exc}")
        return 2
    print(f"Self-test: PASS (token occurrences={occurrences}, distinct={len(colors)}, "
          f"distinct_rgba={len(variants)})")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ts", action="store_true")
    parser.add_argument("--office", action="store_true")
    parser.add_argument("--pptx", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.ts:
        return run_ts()
    if args.office:
        return run_office()
    if args.pptx:
        return run_pptx()
    if args.self_test:
        return run_self_test()
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
