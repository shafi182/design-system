"""Independent regression tests for build/validate_artifacts.py (M8.5.1 D1).

Covers the ``--self-test`` entry point's fail-closed contract for resolved
token data: missing file, malformed JSON, schema-complete-but-invalid colour,
and a missing required token.  Each failure must exit 2 with a single
diagnostic line and no traceback, never exit 1 with an uncaught exception.

The validator is exercised as a subprocess against a throwaway fixture tree;
these tests do not import it and do not reuse its in-file self-tests.  The one
exception is ``ColorTraversalSemantics``, which loads the module purely to
exercise the RGB/RGBA counting helpers on synthetic payloads (no file access).
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VALIDATOR = REPO / "build" / "validate_artifacts.py"
TOKENS = Path("dist") / "json" / "tokens.resolved.json"
INVALID_CELL = "professional.light"
INVALID_TOKEN = "text.primary"
INVALID_SLOT = "dk1"
OFFICE_SLOT_TOKEN = "brand.primary"
OFFICE_SLOT = "accent1"
NON_OFFICE_TOKEN = "overlay.scrim"
REAL_OCCURRENCES = 624
REAL_DISTINCT_RGB = 53
REAL_DISTINCT_RGBA = 60


def _load_validator():
    spec = importlib.util.spec_from_file_location(
        "validate_artifacts_under_test", VALIDATOR
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load validator from {VALIDATOR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hardlink_tree(src, dst):
    shutil.copytree(src, dst, copy_function=os.link)


class SelfTestTokenDataErrors(unittest.TestCase):
    """`--self-test` must fail closed (exit 2, one line) on bad token data."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        (self.root / "build").mkdir(parents=True)
        os.link(VALIDATOR, self.root / "build" / "validate_artifacts.py")
        _hardlink_tree(REPO / "dist", self.root / "dist")
        _hardlink_tree(REPO / "examples", self.root / "examples")
        self.tokens_path = self.root / TOKENS

    def tearDown(self):
        self._tmp.cleanup()

    def _write_tokens(self, payload):
        # Unlink first: the fixture file is a hardlink to the repository copy
        # and must never be modified in place.
        if self.tokens_path.exists():
            self.tokens_path.unlink()
        text = payload if isinstance(payload, str) else json.dumps(payload)
        self.tokens_path.write_text(text, encoding="utf-8")

    def _real_tokens(self):
        return json.loads((REPO / TOKENS).read_text(encoding="utf-8"))

    def _run_self_test(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(
            [sys.executable,
             str(self.root / "build" / "validate_artifacts.py"), "--self-test"],
            cwd=str(self.root), env=env, capture_output=True, text=True,
        )

    def _assert_fail_closed(self, proc, needle):
        self.assertEqual(
            proc.returncode, 2,
            msg=f"expected rc=2, got {proc.returncode}\n"
                f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}",
        )
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("Traceback", proc.stdout)
        self.assertNotIn("Self-test: PASS", proc.stdout)
        lines = [line for line in proc.stderr.splitlines() if line.strip()]
        self.assertEqual(
            len(lines), 1, msg=f"expected one diagnostic line, got {lines!r}",
        )
        self.assertIn(needle, lines[0])

    def test_missing_token_data(self):
        self.tokens_path.unlink()
        self._assert_fail_closed(self._run_self_test(), "token data missing")

    def test_malformed_token_data(self):
        self._write_tokens("{not json")
        self._assert_fail_closed(self._run_self_test(), "token data unreadable")

    def test_invalid_token_data(self):
        tokens = self._real_tokens()
        tokens[INVALID_CELL][INVALID_TOKEN] = "zzzzzz"
        self._write_tokens(tokens)
        self._assert_fail_closed(
            self._run_self_test(),
            f"resolved token invalid: {INVALID_CELL}:{INVALID_TOKEN} "
            f"[a:{INVALID_SLOT}] (expected 6-digit hex)",
        )

    def test_alpha_rejected_in_office_slot(self):
        tokens = self._real_tokens()
        tokens[INVALID_CELL][OFFICE_SLOT_TOKEN] = "#24545AFF"
        self._write_tokens(tokens)
        self._assert_fail_closed(
            self._run_self_test(),
            f"resolved token invalid: {INVALID_CELL}:{OFFICE_SLOT_TOKEN} "
            f"[a:{OFFICE_SLOT}] (expected 6-digit hex)",
        )

    def test_alpha_accepted_outside_office_slots(self):
        # The six-digit restriction is an Office boundary, not a global one:
        # an 8-digit value in a non-Office slot must not fail the self-test.
        tokens = self._real_tokens()
        tokens[INVALID_CELL][NON_OFFICE_TOKEN] = "#172B4D99"
        self._write_tokens(tokens)
        proc = self._run_self_test()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("Self-test: PASS", proc.stdout)
        self.assertEqual(proc.stderr.strip(), "")

    def test_real_data_rgb_and_rgba_counts(self):
        proc = self._run_self_test()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        # Whole-line match, not a substring: "6240"/"530"/"600" must not pass.
        expected = (
            f"Self-test: PASS (token occurrences={REAL_OCCURRENCES}, "
            f"distinct={REAL_DISTINCT_RGB}, "
            f"distinct_rgba={REAL_DISTINCT_RGBA})"
        )
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertIn(expected, lines)

    def test_token_color_set_two_value_contract(self):
        """The pre-M8.6.4 helper keeps its exact two-value contract."""
        mod = _load_validator()
        result = mod.token_color_set()
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        occurrences, colors = result
        self.assertEqual(occurrences, REAL_OCCURRENCES)
        self.assertIsInstance(colors, set)
        self.assertEqual(colors, set(mod._walk_colors(mod._token_data())))
        self.assertEqual(len(colors), REAL_DISTINCT_RGB)

    def test_missing_required_token(self):
        tokens = self._real_tokens()
        del tokens[INVALID_CELL][INVALID_TOKEN]
        self._write_tokens(tokens)
        self._assert_fail_closed(
            self._run_self_test(),
            f"resolved token missing: {INVALID_CELL}:{INVALID_TOKEN}",
        )

    def test_normal_self_test_passes(self):
        proc = self._run_self_test()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("Self-test: PASS", proc.stdout)
        self.assertEqual(proc.stderr.strip(), "")


class ColorTraversalSemantics(unittest.TestCase):
    """RGB vs RGBA counting on synthetic payloads (M8.6.4 R4).

    Semantics under test: the RGB metric collapses every value to its six-digit
    portion, so alpha variants of one colour count once; the RGBA metric keeps
    the alpha byte and normalises a 6-digit value to its opaque ``FF`` variant,
    because the token language has no "unspecified alpha" state.
    """

    @classmethod
    def setUpClass(cls):
        cls.mod = _load_validator()

    def _counts(self, payload):
        rgb = set(self.mod._walk_colors(payload))
        rgba = set(self.mod._walk_color_variants(payload))
        return rgb, rgba

    def test_same_rgb_two_alphas(self):
        rgb, rgba = self._counts({"a": "#142C3614", "b": "#142C361F"})
        self.assertEqual(rgb, {"142C36"})
        self.assertEqual(rgba, {"#142C3614", "#142C361F"})

    def test_different_rgb(self):
        rgb, rgba = self._counts({"a": "#142C36", "b": "#1A1A1A"})
        self.assertEqual(rgb, {"142C36", "1A1A1A"})
        self.assertEqual(rgba, {"#142C36FF", "#1A1A1AFF"})

    def test_six_digit_normalises_to_opaque(self):
        # An omitted alpha and an explicit FF denote the same colour.
        rgb, rgba = self._counts({"a": "#142C36", "b": "#142c36ff"})
        self.assertEqual(rgb, {"142C36"})
        self.assertEqual(rgba, {"#142C36FF"})

    def test_malformed_values_ignored(self):
        rgb, rgba = self._counts(
            {"a": "zzzzzz", "b": "#12345", "c": "#142C36B3", "d": "transparent"}
        )
        self.assertEqual(rgb, {"142C36"})
        self.assertEqual(rgba, {"#142C36B3"})

    def test_case_insensitive_rgba_dedup(self):
        # Casing is not a colour distinction: both spellings collapse to one.
        rgb, rgba = self._counts({"a": "#142c36b3", "b": "#142C36B3"})
        self.assertEqual(rgb, {"142C36"})
        self.assertEqual(rgba, {"#142C36B3"})

    def test_nested_list_tuple_parity(self):
        # Both walkers must recurse identically through dict -> list -> tuple.
        payload = {
            "outer": [
                {"a": "#142C36", "b": ["#24545A", ("#142C3614", "#24545AFF")]},
                ("#142C36B3", {"c": "#142c36ff"}),
                ["zzzzzz", "transparent", "#12345"],
            ],
            "scalar": "#1A1A1A",
        }
        rgb_occurrences = list(self.mod._walk_colors(payload))
        rgba_occurrences = list(self.mod._walk_color_variants(payload))
        # Seven valid colour strings nested three levels deep: each source
        # string yields exactly once, so the yield multiset is pinned exactly.
        self.assertEqual(
            sorted(rgb_occurrences),
            sorted(["142C36"] * 4 + ["24545A"] * 2 + ["1A1A1A"]),
        )
        self.assertEqual(
            sorted(rgba_occurrences),
            sorted(
                ["#142C36FF"] * 2
                + ["#24545AFF"] * 2
                + ["#142C3614", "#142C36B3", "#1A1A1AFF"]
            ),
        )
        self.assertEqual(len(rgb_occurrences), len(rgba_occurrences))
        rgb, rgba = self._counts(payload)
        self.assertEqual(rgb, {"142C36", "24545A", "1A1A1A"})
        self.assertEqual(
            rgba,
            {"#142C36FF", "#24545AFF", "#142C3614", "#142C36B3", "#1A1A1AFF"},
        )


class OfficeDocTypeMapping(unittest.TestCase):
    """A-consistent: each Office theme is validated against its own palette cell.

    Before P3, ``run_office`` mapped ``theme-scheme.xml`` to the ``consulting``
    cell, so the professional theme was validated against the wrong cell and
    passed only because the two cells share every Office slot. Since
    A-consistent, consulting no longer owns an Office theme at all.
    """

    @classmethod
    def setUpClass(cls):
        cls.mod = _load_validator()

    def test_every_office_file_has_its_own_document_type(self):
        self.assertEqual(
            set(self.mod.OFFICE_DOC_TYPES),
            {path.name for path in self.mod.OFFICE_FILES},
        )
        self.assertEqual(self.mod.OFFICE_DOC_TYPES["theme-scheme.xml"], "professional")
        self.assertEqual(self.mod.OFFICE_DOC_TYPES["theme-scheme-adventurous.xml"], "adventurous")

    def test_consulting_owns_no_palette_scoped_artifact(self):
        self.assertNotIn("theme-scheme-consulting.xml", self.mod.OFFICE_DOC_TYPES)
        self.assertEqual(len(self.mod.OFFICE_FILES), 2)
        self.assertEqual(len(self.mod.TS_FILES), 2)
        self.assertEqual(set(self.mod._office_expected()),
                         set(self.mod.OFFICE_DOC_TYPES.values()))

    def test_professional_theme_is_not_validated_as_consulting(self):
        expected = self.mod._office_expected()
        professional = dict(expected["professional"])
        slot = "accent1"
        professional[slot] = "010203" if professional[slot] != "010203" else "040506"
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / "theme-scheme.xml"
            staged.write_bytes(self.mod.OFFICE_DIR.joinpath("theme-scheme.xml").read_bytes())
            original_files = self.mod.OFFICE_FILES
            original_expected = self.mod._office_expected
            setattr(self.mod, "OFFICE_FILES", [staged])
            setattr(self.mod, "_office_expected", lambda: {
                "professional": professional,
                "adventurous": expected["adventurous"],
            })
            try:
                status = self.mod.run_office()
            finally:
                setattr(self.mod, "OFFICE_FILES", original_files)
                setattr(self.mod, "_office_expected", original_expected)
        self.assertEqual(status, 1, "professional theme mismatch was not reported")


if __name__ == "__main__":
    unittest.main()
