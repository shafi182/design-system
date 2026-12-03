#!/usr/bin/env python3
"""M8.1 — pipeline / serializer regression suite (29 tests).

Sections (plan §8.1), 7 + 6 + 5 + 5 + 6 = 29:

A. loader / alias semantics (7)
   1  test_missing_token_file_raises_filenotfound
   2  test_malformed_json_raises_decode_error
   3  test_alias_target_missing_raises_keyerror
   4  test_alias_cycle_two_nodes_raises_keyerror
   5  test_self_alias_raises_keyerror
   6  test_current_lax_shadow_missing_spread_raises_keyerror
   7  test_current_lax_dimension_string_value_coerces

B. resolution / merge / flatten (6)
   8  test_alias_chain_twenty_hops_inherits_type
   9  test_thousand_tokens_flatten_resolve_serialize_under_two_seconds
   10 test_merge_precedence_component_over_semantic_over_core
   11 test_flatten_skips_metadata_and_bare_groups
   12 test_light_only_cell_dark_lookup_defaults_to_empty
   13 test_deep_merge_replaces_lists

C. end-to-end build (5)
   14 test_full_build_reproduces_committed_dist
   15 test_check_mode_on_real_tree_passes_without_writing
   16 test_check_mode_fails_on_low_contrast_tamper
   17 test_stale_artifact_sweep_removes_unknown_file
   18 test_main_entry_point_is_hermetic_under_redirected_paths   <- MINOR-03

D. frozen baseline (5)
   19 test_fixture_integrity
   20 test_canonical_matches_frozen_baseline                  <- primary independent evidence
   21 test_adapter_matches_frozen_baseline__secondary         <- secondary adapter assertion
   22 test_adapter_delegates_to_canonical__not_independent    <- sanity check, NOT evidence
   23 test_strictness_matrix                                  <- rows 1-28 of plan §6.5

E. document-type declaration parity (6)                        <- MR-34 / NF-3, O3
   24 test_declarations_agree_across_independent_sources
   25 test_baseline_manifest_is_four_families_by_three_types
   26 test_cross_check_flags_every_divergent_source
   27 test_live_module_mutation_is_detected_and_restored
   28 test_non_literal_structure_declaration_is_rejected
   29 test_palette_axis_is_a_strict_subset_of_document_types

Baseline independence (plan §6.3). ``fixtures/serialized_tokens_v1.json`` is
generated once from ``build.css_value`` — the *adapter* — at the pre-unification
commit, and committed. Test 20 never calls the adapter: it compares
``css_gen.serialize_css_value`` (the canonical serializer) against those frozen
bytes. Test 21 compares the adapter against the same bytes, so a divergence in
either implementation fails. Test 22 only asserts the adapter's current
delegation-by-equality and proves nothing about the baseline.

Rows 12-28 of the strictness matrix are today's lax ``css_value`` behaviour and
are tagged ``test_current_lax_*`` at the subTest level so M8.3 can flip exactly
those expectations inside this one test body (plan §6.6; the 22-test budget in
§8.1 fixes the method count, so the tag lives on the subTest label). Test 18 is
outside that M8.1 budget — it was added under MINOR-03 and changes no other
method's numbering rationale beyond the shift above.

Section E is likewise outside the M8.1 budget. It was added under MR-34 / NF-3
as O3: MR-34 itself closed as DOCUMENT AND ACCEPT, so the document-type axis
stays declared literally at each site — no registry, and no derivation from the
token tree the validators check. Section E only asserts that those independent
declarations still agree, and fails naming the source that diverged.

Run:
    python build/test_pipeline.py -v
    python -m unittest build.test_pipeline -v
    python build/test_pipeline.py --emit-baseline [--force]   # regenerate fixture

Nothing here writes inside the repository: every build goes to a ``mkdtemp()``
tree that is removed afterwards.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import datetime
import functools
import hashlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BUILD_DIR = Path(__file__).resolve().parent
ROOT = BUILD_DIR.parent
TOKENS = ROOT / "tokens"
DIST = ROOT / "dist"
FIXTURE_PATH = BUILD_DIR / "fixtures" / "serialized_tokens_v1.json"

EXPECTED_DIST_FILES = 13
EXPECTED_DIST_BYTES = 163_808  # A-consistent: consulting owns no palette-scoped artifact
# build.py:main reports ``sum(len(p.read_bytes()))`` — a true byte count, equal
# to the on-disk total asserted above. (Before F-13 it summed ``read_text()``
# lengths, i.e. characters, and printed 180,713.)
# Same anchor as ``test_palette_identity.EXPECTED_DIST_AGGREGATE`` (F-3 §6.2 G2):
# sha256 over ``<sha256>  dist/<relpath>\n`` lines in sorted order. Duplicated
# deliberately — a test that derives the expectation from the tree it just built
# cannot detect a wrong build.
EXPECTED_DIST_AGGREGATE = "7d8ba3e66e0caee41bbd14b369bbbbcf101e8073c4cd6ef146c03a1de90e11ff"
CELLS = (
    "adventurous.dark",
    "adventurous.light",
    "consulting.dark",
    "consulting.light",
    "professional.dark",
    "professional.light",
)
TOKENS_PER_CELL = 191
TOTAL_INSTANCES = 1146
BASELINE_SERIALIZER = "build.css_value (pre-unification, e3ff288)"


def _load_module(path: Path, name: str):
    """Load a sibling module by path so the suite works as a script *and* as
    ``from build import test_pipeline`` (where ``build`` is already the package)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build = _load_module(BUILD_DIR / "build.py", "signal_build_under_test")
css_gen = _load_module(BUILD_DIR / "css_gen.py", "signal_css_gen_under_test")


# ---------------------------------------------------------------- helpers


def fingerprint(cells: dict[str, dict[str, str]]) -> str:
    """SHA-256 over ``cell<TAB>name<TAB>value<LF>`` in canonical order."""
    digest = hashlib.sha256()
    for cell in CELLS:
        for name in sorted(cells[cell]):
            digest.update(f"{cell}\t{name}\t{cells[cell][name]}\n".encode("utf-8"))
    return digest.hexdigest()


@functools.lru_cache(maxsize=1)
def live_cells() -> dict[str, dict]:
    """The six resolved cells, built exactly as ``build.py:main`` builds them."""
    core = build.flatten(build.load_tree(list((TOKENS / "core").glob("*.json"))))
    comp = build.flatten(build.load_tree(list((TOKENS / "component").glob("*.json"))))
    themes = {
        path.stem.replace(".tokens", ""): path
        for path in sorted((TOKENS / "semantic").glob("*.tokens.json"))
    }
    cells = {}
    for name in CELLS:
        merged = {**core, **build.flatten(build.load_tree([themes[name]])), **comp}
        cells[name] = build.resolve_aliases(merged)
    return cells


def load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def fixture_cells() -> dict[str, dict[str, str]]:
    return load_fixture()["cells"]


def _run_main(argv: list[str]) -> tuple[int, str]:
    """Call ``build.main()`` in-process with ``sys.argv`` patched; return (rc, stdout)."""
    original = sys.argv[:]
    sys.argv = list(argv)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = build.main()
    finally:
        sys.argv = original
    return rc, buf.getvalue()


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class _Opaque:
    """Arbitrary object with a stable ``str()`` for strictness row 28."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return "OBJ"

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return "<Opaque>"


class _TempDir:
    """``mkdtemp`` with guaranteed removal."""

    def __init__(self, prefix: str) -> None:
        self.path = Path(tempfile.mkdtemp(prefix=prefix))

    def __enter__(self) -> Path:
        return self.path

    def __exit__(self, *exc_info) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


# ---------------------------------------------------------------- section A


class TestLoaderAndAliases(unittest.TestCase):
    """A. loader / alias semantics (7 tests)."""

    def test_missing_token_file_raises_filenotfound(self):
        with _TempDir("m8_1_missing_") as tmp:
            with self.assertRaises(FileNotFoundError):
                build.load_tree([tmp / "does-not-exist.tokens.json"])

    def test_malformed_json_raises_decode_error(self):
        with _TempDir("m8_1_badjson_") as tmp:
            bad = tmp / "bad.tokens.json"
            bad.write_text('{"broken": [1, 2,}', encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                build.load_tree([bad])

    def test_alias_target_missing_raises_keyerror(self):
        with self.assertRaises(KeyError) as ctx:
            build.resolve_aliases({"a": {"$type": "color", "$value": "{color.nope}"}})
        self.assertEqual(ctx.exception.args[0], "alias target not found: {color.nope}")

    def test_alias_cycle_two_nodes_raises_keyerror(self):
        tokens = {
            "a": {"$type": "color", "$value": "{b}"},
            "b": {"$type": "color", "$value": "{a}"},
        }
        with self.assertRaises(KeyError) as ctx:
            build.resolve_aliases(tokens)
        self.assertEqual(ctx.exception.args[0], "alias cycle: a -> b -> a")

    def test_self_alias_raises_keyerror(self):
        with self.assertRaises(KeyError) as ctx:
            build.resolve_aliases({"a": {"$type": "color", "$value": "{a}"}})
        self.assertEqual(ctx.exception.args[0], "alias cycle: a -> a")

    def test_current_lax_shadow_missing_spread_raises_keyerror(self):
        """M8.3: was KeyError('spread') via the lax adapter; now strict ValueError."""
        node = {
            "$type": "shadow",
            "$value": {
                "offsetX": {"value": 0, "unit": "px"},
                "offsetY": {"value": 1, "unit": "px"},
                "blur": {"value": 3, "unit": "px"},
                "color": "#142C3614",
            },
        }
        with self.assertRaises(ValueError) as ctx:
            build.css_value(node)
        self.assertIn("unserializable token value", str(ctx.exception))
        self.assertIn("(shape: dict[", str(ctx.exception))

    def test_current_lax_dimension_string_value_coerces(self):
        """M8.3: was '12px' coercion via the lax adapter; now strict ValueError."""
        node = {"$type": "dimension", "$value": {"value": "12", "unit": "px"}}
        with self.assertRaises(ValueError) as ctx:
            build.css_value(node)
        self.assertIn("non-numeric dimension value", str(ctx.exception))


# ---------------------------------------------------------------- section B


class TestResolutionMergeFlatten(unittest.TestCase):
    """B. resolution / merge / flatten (6 tests)."""

    def test_alias_chain_twenty_hops_inherits_type(self):
        tokens: dict[str, dict] = {"t20": {"$type": "color", "$value": "#142C36"}}
        for index in range(19, -1, -1):
            tokens[f"t{index}"] = {"$value": "{t%d}" % (index + 1)}
        resolved = build.resolve_aliases(tokens)
        self.assertEqual(len(resolved), 21)
        self.assertEqual(resolved["t0"]["$value"], "#142C36")
        self.assertEqual(resolved["t0"]["$type"], "color")
        self.assertEqual(resolved["t0"]["$alias"], "t1")
        self.assertEqual(resolved["t10"]["$value"], "#142C36")
        self.assertNotIn("$alias", resolved["t20"])

    def test_thousand_tokens_flatten_resolve_serialize_under_two_seconds(self):
        raw = {
            "group": {
                f"t{index:04d}": {"$type": "dimension", "$value": {"value": index, "unit": "px"}}
                for index in range(1000)
            }
        }
        start = time.perf_counter()
        flat = build.flatten(raw)
        resolved = build.resolve_aliases(flat)
        serialized = {name: css_gen.serialize_css_value(node["$value"], name)
                      for name, node in resolved.items()}
        elapsed = time.perf_counter() - start
        self.assertEqual(len(flat), 1000)
        self.assertEqual(len(resolved), 1000)
        self.assertEqual(serialized["group.t0000"], "0px")
        self.assertEqual(serialized["group.t0999"], "999px")
        self.assertLess(elapsed, 2.0, f"1000 tokens took {elapsed:.3f}s (limit 2.0s)")

    def test_merge_precedence_component_over_semantic_over_core(self):
        core = {"x": {"$value": "core"}, "core-only": {"$value": "core"}}
        semantic = {"x": {"$value": "semantic"}, "semantic-only": {"$value": "semantic"}}
        component = {"x": {"$value": "component"}, "component-only": {"$value": "component"}}
        merged = {**core, **semantic, **component}
        self.assertEqual(merged["x"]["$value"], "component")
        self.assertEqual({**core, **semantic}["x"]["$value"], "semantic")
        self.assertEqual(core["x"]["$value"], "core")
        self.assertEqual(
            sorted(merged), ["component-only", "core-only", "semantic-only", "x"]
        )

    def test_flatten_skips_metadata_and_bare_groups(self):
        raw = {
            "$schema": "https://design-tokens.github.io/community-group/format/",
            "group": {"$type": "color"},
            "real": {"$type": "color", "$value": "#142C36"},
        }
        flat = build.flatten(raw)
        self.assertEqual(list(flat), ["real"])
        self.assertEqual(flat["real"]["$value"], "#142C36")

    def test_light_only_cell_dark_lookup_defaults_to_empty(self):
        light = live_cells()["professional.light"]
        built = {"x.light": light}
        dark = built.get("x.dark", {})
        self.assertEqual(dark, {})
        # emit_docs(light, dark) ignores its dark argument today: a light-only
        # cell renders, and renders identically to a light/light pair.
        self.assertEqual(build.emit_docs(light, dark), build.emit_docs(light, light))
        self.assertIn("<!doctype html>", build.emit_docs(light, dark).lower())

    def test_deep_merge_replaces_lists(self):
        self.assertEqual(build.deep_merge({"a": [1, 2]}, {"a": [3]}), {"a": [3]})
        self.assertEqual(build.deep_merge({"a": {"b": 1}}, {"a": {"c": 2}}), {"a": {"b": 1, "c": 2}})


# ---------------------------------------------------------------- section C


class TestEndToEndBuild(unittest.TestCase):
    """C. end-to-end build (4 tests)."""

    def test_full_build_reproduces_committed_dist(self):
        expected = {
            str(path.relative_to(DIST)): path.read_bytes()
            for path in sorted(DIST.rglob("*"))
            if path.is_file()
        }
        self.assertEqual(len(expected), EXPECTED_DIST_FILES)
        self.assertEqual(sum(len(body) for body in expected.values()), EXPECTED_DIST_BYTES)

        with _TempDir("m8_1_build_") as tmp:
            original = build.DIST
            build.DIST = tmp
            self.addCleanup(setattr, build, "DIST", original)
            rc, out = _run_main(["build.py"])
            produced = {
                str(path.relative_to(tmp)): path.read_bytes()
                for path in sorted(tmp.rglob("*"))
                if path.is_file()
            }

        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(produced), sorted(expected))
        self.assertEqual(len(produced), EXPECTED_DIST_FILES)
        self.assertEqual(sum(len(body) for body in produced.values()), EXPECTED_DIST_BYTES)
        self.assertEqual([name for name in expected if produced.get(name) != expected[name]], [])
        self.assertIn(
            f"wrote {EXPECTED_DIST_FILES} files, {EXPECTED_DIST_BYTES:,} bytes into dist/",
            out,
        )

    def test_check_mode_on_real_tree_passes_without_writing(self):
        before = _tree_hashes(DIST)
        rc, out = _run_main(["build.py", "--check"])
        after = _tree_hashes(DIST)
        self.assertEqual(rc, 0, out[-2000:])
        self.assertEqual(before, after)
        self.assertTrue(out.rstrip().endswith("All checks passed."), out[-500:])

    def test_check_mode_fails_on_low_contrast_tamper(self):
        with _TempDir("m8_1_tamper_") as tmp:
            ignore = shutil.ignore_patterns("__pycache__")
            shutil.copytree(BUILD_DIR, tmp / "build", ignore=ignore)
            shutil.copytree(TOKENS, tmp / "tokens", ignore=ignore)
            target = tmp / "tokens" / "semantic" / "professional.light.tokens.json"
            data = json.loads(target.read_text(encoding="utf-8"))
            data["text"]["primary"]["$value"] = data["surface"]["base"]["$value"]
            target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "build/build.py", "--check"],
                cwd=str(tmp),
                capture_output=True,
                text=True,
            )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("light: text.primary on surface.base", proc.stdout)
        self.assertIn("FAIL", proc.stdout)

    def test_stale_artifact_sweep_removes_unknown_file(self):
        with _TempDir("m8_1_stale_") as tmp:
            (tmp / "stale.txt").write_text("left over\n", encoding="utf-8")
            original = build.DIST
            build.DIST = tmp
            self.addCleanup(setattr, build, "DIST", original)
            rc, out = _run_main(["build.py"])
            stale_exists = (tmp / "stale.txt").exists()
        self.assertEqual(rc, 0, out)
        self.assertFalse(stale_exists)
        self.assertIn("removed stale stale.txt", out)

    def test_main_entry_point_is_hermetic_under_redirected_paths(self):
        """MINOR-03 — production composition is reachable and hermetic.

        ``build.main`` composes every cell inline at ``build.py:316``
        (``resolve_aliases({**core, **sem, **comp_raw})``). Test 14 compares the
        produced bytes with the committed tree but still reads ``tokens/`` from the
        repository; this test redirects *both* ``build.TOKENS`` and ``build.DIST``
        into a temporary tree, so the entry point is shown to depend on nothing
        outside the paths it is handed. The aggregate is pinned against the same
        anchor ``test_palette_identity`` uses, so a build that drops, renames or
        silently rewrites an artifact fails here even if ``dist/`` were
        regenerated in the same commit.
        """
        repo_before = _tree_hashes(DIST)
        with _TempDir("min03_entry_") as tmp:
            ignore = shutil.ignore_patterns("__pycache__")
            shutil.copytree(TOKENS, tmp / "tokens", ignore=ignore)
            original_tokens, original_dist = build.TOKENS, build.DIST
            try:
                build.TOKENS = tmp / "tokens"
                build.DIST = tmp / "dist"
                rc, out = _run_main(["build.py"])  # restores sys.argv itself
            finally:  # restore the module globals even if main() raises
                build.TOKENS, build.DIST = original_tokens, original_dist
            produced = {
                path.relative_to(tmp).as_posix(): path.read_bytes()
                for path in sorted((tmp / "dist").rglob("*"))
                if path.is_file()
            }

        self.assertEqual(rc, 0, out)
        self.assertEqual(len(produced), EXPECTED_DIST_FILES)
        self.assertEqual(sum(len(body) for body in produced.values()), EXPECTED_DIST_BYTES)
        aggregate = hashlib.sha256(
            "".join(
                f"{hashlib.sha256(produced[name]).hexdigest()}  {name}\n"
                for name in sorted(produced)
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(aggregate, EXPECTED_DIST_AGGREGATE)
        self.assertIn(
            f"wrote {EXPECTED_DIST_FILES} files, {EXPECTED_DIST_BYTES:,} bytes into dist/",
            out,
        )
        self.assertEqual(_tree_hashes(DIST), repo_before, "real dist/ must stay untouched")


# ---------------------------------------------------------------- section D


class TestFrozenBaseline(unittest.TestCase):
    """D. frozen baseline (5 tests)."""

    def test_fixture_integrity(self):
        self.assertTrue(FIXTURE_PATH.is_file(), f"missing fixture: {FIXTURE_PATH}")
        data = load_fixture()

        self.assertEqual(sorted(data), ["__meta__", "cells"])
        meta = data["__meta__"]
        for key in (
            "generated_from_commit",
            "generated_by",
            "generated_at_utc",
            "serializer",
            "cells",
            "declarations_per_cell",
            "instances",
            "fingerprint_sha256",
        ):
            self.assertIn(key, meta)

        self.assertEqual(meta["instances"], TOTAL_INSTANCES)
        self.assertEqual(meta["cells"], list(CELLS))
        self.assertEqual(meta["declarations_per_cell"], TOKENS_PER_CELL)
        self.assertEqual(meta["serializer"], BASELINE_SERIALIZER)

        cells = data["cells"]
        self.assertEqual(tuple(cells), CELLS)

        counts = {cell: len(cells[cell]) for cell in CELLS}
        self.assertEqual(counts, {cell: TOKENS_PER_CELL for cell in CELLS})
        self.assertEqual(sum(counts.values()), TOTAL_INSTANCES)

        for cell in CELLS:
            for name, value in cells[cell].items():
                self.assertIsInstance(value, str, f"{cell} / {name} is not a string")
                self.assertNotIn("\t", value)
                self.assertNotIn("\n", value)

        self.assertEqual(fingerprint(cells), meta["fingerprint_sha256"])

    def test_canonical_matches_frozen_baseline(self):
        fixture = load_fixture()
        cells = fixture["cells"]
        actual_cells = live_cells()

        mismatches = []
        compared = 0
        for cell in CELLS:
            names = sorted(cells[cell])
            self.assertEqual(names, sorted(actual_cells[cell]), f"{cell}: token name set drifted")
            for name in names:
                actual = css_gen.serialize_css_value(actual_cells[cell][name]["$value"], name)
                compared += 1
                if actual != cells[cell][name]:
                    mismatches.append(
                        {"cell": cell, "name": name, "expected": cells[cell][name], "actual": actual}
                    )

        actual_fingerprint = fingerprint(
            {
                cell: {
                    name: css_gen.serialize_css_value(actual_cells[cell][name]["$value"], name)
                    for name in sorted(actual_cells[cell])
                }
                for cell in CELLS
            }
        )
        fingerprint_state = "ok" if actual_fingerprint == fixture["__meta__"]["fingerprint_sha256"] else "MISMATCH"
        print(
            f"\n{compared} instances, {len(mismatches)} diffs, fingerprint {fingerprint_state}",
            flush=True,
        )

        if mismatches:
            scratch = Path(tempfile.mkdtemp(prefix="m8_1_mismatches_"))
            artifact = scratch / "mismatches.json"
            artifact.write_text(json.dumps(mismatches, indent=2) + "\n", encoding="utf-8")
            for row in mismatches:
                print(f"  {row['cell']} {row['name']}: expected {row['expected']!r} got {row['actual']!r}")
            print(f"  mismatches.json: {artifact}")

        self.assertEqual(compared, TOTAL_INSTANCES)
        self.assertEqual(mismatches, [])

    def test_adapter_matches_frozen_baseline__secondary(self):
        cells = fixture_cells()
        actual_cells = live_cells()

        mismatches = []
        compared = 0
        for cell in CELLS:
            for name in sorted(cells[cell]):
                actual = build.css_value(actual_cells[cell][name])
                compared += 1
                if actual != cells[cell][name]:
                    mismatches.append(
                        {"cell": cell, "name": name, "expected": cells[cell][name], "actual": actual}
                    )

        print(f"\n{compared} instances, {len(mismatches)} diffs (adapter, secondary)", flush=True)
        self.assertEqual(compared, TOTAL_INSTANCES)
        self.assertEqual(mismatches, [])

    def test_adapter_delegates_to_canonical__not_independent(self):
        actual_cells = live_cells()
        divergences = []
        compared = 0
        for cell in CELLS:
            for name in sorted(actual_cells[cell]):
                node = actual_cells[cell][name]
                compared += 1
                if build.css_value(node) != css_gen.serialize_css_value(node["$value"], name):
                    divergences.append({"cell": cell, "name": name})

        print(f"\n{compared} instances, {len(divergences)} adapter/canonical divergences (sanity only)", flush=True)
        self.assertEqual(compared, TOTAL_INSTANCES)
        self.assertEqual(divergences, [])

    def test_strictness_matrix(self):
        strict_rows = [
            ("row01_hex", {"$type": "color", "$value": "#142C36"}, "#142C36"),
            ("row02_plain_32px", {"$type": "dimension", "$value": "32px"}, "32px"),
            ("row03_keyword_transparent", {"$type": "color", "$value": "transparent"}, "transparent"),
            ("row04_dimension_12px", {"$type": "dimension", "$value": {"value": 12, "unit": "px"}}, "12px"),
            ("row05_dimension_negative_em", {"$type": "dimension", "$value": {"value": -0.02, "unit": "em"}}, "-0.02em"),
            ("row06_duration_120ms", {"$type": "duration", "$value": {"value": 120, "unit": "ms"}}, "120ms"),
            (
                "row07_shadow",
                {
                    "$type": "shadow",
                    "$value": {
                        "offsetX": {"value": 0, "unit": "px"},
                        "offsetY": {"value": 1, "unit": "px"},
                        "blur": {"value": 3, "unit": "px"},
                        "spread": {"value": 0, "unit": "px"},
                        "color": "#142C3614",
                    },
                },
                "0px 1px 3px 0px #142C3614",
            ),
            ("row08_font_family_single", {"$type": "fontFamily", "$value": ["Manrope"]}, "Manrope"),
            (
                "row09_font_family_multi",
                {"$type": "fontFamily", "$value": ["IBM Plex Sans", "sans-serif"]},
                "'IBM Plex Sans', sans-serif",
            ),
            ("row10_number_float", {"$type": "number", "$value": 1.0}, "1.0"),
            ("row11_number_zero", {"$type": "number", "$value": 0}, "0"),
        ]

        for label, node, expected in strict_rows:
            with self.subTest(row=label):
                self.assertEqual(build.css_value(node), expected)
                self.assertEqual(css_gen.serialize_css_value(node["$value"], label), expected)

        shadow_full = {
            "offsetX": {"value": 0, "unit": "px"},
            "offsetY": {"value": 1, "unit": "px"},
            "blur": {"value": 3, "unit": "px"},
            "spread": {"value": 0, "unit": "px"},
            "color": "#142C3614",
        }
        shadow_no_spread = {key: value for key, value in shadow_full.items() if key != "spread"}

        # M8.3: build.css_value() now delegates to the canonical serializer, so the
        # adapter column is gone — both paths must reject with ValueError.
        # (label, node, canonical ValueError substring)
        # Exception-type changes recorded by M8.3: row21 KeyError("unit") -> ValueError,
        # row22 KeyError("spread") -> ValueError, row26 TypeError -> ValueError.
        lax_rows = [
            ("test_current_lax_row12_empty_string", {"$type": "color", "$value": ""}, "empty token value"),
            ("test_current_lax_row13_semicolon", {"$type": "color", "$value": "a;b"}, "CSS delimiters"),
            ("test_current_lax_row14_newline", {"$type": "color", "$value": "a\nb"}, "CSS delimiters"),
            ("test_current_lax_row15_braces", {"$type": "color", "$value": "a{b}"}, "CSS delimiters"),
            ("test_current_lax_row16_bool", {"$type": "number", "$value": True}, "(shape: bool)"),
            ("test_current_lax_row17_none", {"$type": "color", "$value": None}, "unserializable token value None"),
            (
                "test_current_lax_row18_dimension_string_number",
                {"$type": "dimension", "$value": {"value": "12", "unit": "px"}},
                "non-numeric dimension value",
            ),
            (
                "test_current_lax_row19_dimension_bad_unit",
                {"$type": "dimension", "$value": {"value": 12, "unit": "px;}"}},
                "invalid dimension unit",
            ),
            (
                "test_current_lax_row20_dimension_empty_unit",
                {"$type": "dimension", "$value": {"value": 12, "unit": ""}},
                "invalid dimension unit",
            ),
            (
                "test_current_lax_row21_dimension_missing_unit",
                {"$type": "dimension", "$value": {"value": 12}},
                "(shape: dict['value'])",
            ),
            (
                "test_current_lax_row22_shadow_missing_spread",
                {"$type": "shadow", "$value": shadow_no_spread},
                "unserializable token value",
            ),
            (
                "test_current_lax_row23_shadow_empty_color",
                {"$type": "shadow", "$value": {**shadow_full, "color": ""}},
                "invalid shadow color",
            ),
            ("test_current_lax_row24_font_list_empty", {"$type": "fontFamily", "$value": []}, "empty font-family list"),
            (
                "test_current_lax_row25_font_entry_apostrophe",
                {"$type": "fontFamily", "$value": ["O'Brien"]},
                "invalid font-family entry",
            ),
            ("test_current_lax_row26_font_entry_int", {"$type": "fontFamily", "$value": [1]}, "invalid font-family entry"),
            ("test_current_lax_row27_dict_value", {"$type": "color", "$value": {"a": 1}}, "unserializable token value"),
            ("test_current_lax_row28_object_value", {"$type": "color", "$value": _Opaque()}, "unserializable token value"),
        ]

        for label, node, canonical_substring in lax_rows:
            with self.subTest(row=label):
                with self.assertRaises(ValueError) as adapter_ctx:
                    build.css_value(node, label)
                with self.assertRaises(ValueError) as ctx:
                    css_gen.serialize_css_value(node["$value"], label)
                self.assertIn(canonical_substring, str(ctx.exception))
                # Adapter must be a pure delegation: identical message for identical name.
                self.assertEqual(str(adapter_ctx.exception), str(ctx.exception))


# ---------------------------------------------------------------- section E

# MR-34 / NF-3 closed as DOCUMENT AND ACCEPT: the document-type axis stays
# declared literally at each site (no registry, nothing derived from the tree
# the validators check). Section E is the missing guard — it asserts the
# independent declarations still agree and names the source that diverged.

if str(BUILD_DIR) not in sys.path:  # gates import their siblings by bare name
    sys.path.insert(0, str(BUILD_DIR))

compat = _load_module(BUILD_DIR / "compat.py", "compat")
palette_identity = _load_module(
    BUILD_DIR / "validate_palette_identity.py", "signal_palette_identity_under_test"
)
structure_gate = _load_module(
    BUILD_DIR / "validate_structure.py", "signal_structure_gate_under_test"
)
baseline_generator = _load_module(
    BUILD_DIR / "gen_baselines.py", "signal_gen_baselines_under_test"
)
baseline_verifier = _load_module(
    BUILD_DIR / "verify_baselines.py", "signal_verify_baselines_under_test"
)
baseline_suite = _load_module(
    BUILD_DIR / "test_verify_baselines.py", "signal_baseline_suite_under_test"
)

DOC_TYPE_REFERENCE = "validate_palette_identity.DOCUMENT_TYPES"
DOC_TYPE_SOURCES = (
    DOC_TYPE_REFERENCE,
    "validate_palette_identity.CSS_FILES",
    "validate_structure.expected_keys",
    "tokens/semantic glob",
    "gen_baselines.ARTIFACTS",
    "verify_baselines._EXPECTED_*",
    "test_verify_baselines.EXPECTED_ARTIFACTS",
)


def _literal_assignment(path: Path, name: str):
    """Return the single literal assigned to *name* anywhere in *path*.

    Raises if the declaration is no longer a literal — e.g. someone starts
    deriving it from the token tree it is supposed to check. The parity guard
    compares declarations, never a value computed from the artifact under
    validation (F-3 §6.2 G2).
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == name:
                try:
                    found.append(ast.literal_eval(node.value))
                except ValueError as exc:
                    raise AssertionError(
                        f"{path.name}: {name!r} is no longer a literal declaration ({exc}); "
                        "the parity guard compares declarations, not derived values"
                    ) from exc
    if len(found) != 1:
        raise AssertionError(
            f"{path.name}: expected exactly one literal assignment to {name!r}, "
            f"found {len(found)}"
        )
    return found[0]


def _artifact_doc_types(keys) -> frozenset[str]:
    """Document type is the trailing ``-`` segment of an artifact key or stem."""
    return frozenset(str(key).rsplit("-", 1)[-1] for key in keys)


def _document_type_sources() -> dict[str, frozenset[str]]:
    """Collect every independent declaration of the document-type axis."""
    expected_keys = _literal_assignment(BUILD_DIR / "validate_structure.py", "expected_keys")
    return {
        DOC_TYPE_REFERENCE: frozenset(palette_identity.DOCUMENT_TYPES),
        "validate_palette_identity.CSS_FILES": frozenset(palette_identity.CSS_FILES),
        "validate_structure.expected_keys": frozenset(
            key.rsplit(".", 1)[0] for key in expected_keys
        ),
        "tokens/semantic glob": frozenset(
            path.name.split(".")[0] for path in (TOKENS / "semantic").glob("*.tokens.json")
        ),
        "gen_baselines.ARTIFACTS": _artifact_doc_types(
            Path(path).stem for path in baseline_generator.ARTIFACTS
        ),
        # The manifest is split by nullness, so the axis lives in the union:
        # consulting artifacts are the ones baselines.json records as null.
        "verify_baselines._EXPECTED_*": _artifact_doc_types(
            set(baseline_verifier._EXPECTED_NULL_KEYS)
            | set(baseline_verifier._EXPECTED_NON_NULL_KEYS)
        ),
        "test_verify_baselines.EXPECTED_ARTIFACTS": _artifact_doc_types(
            baseline_suite.EXPECTED_ARTIFACTS
        ),
    }


def _document_type_divergences(sources: dict[str, frozenset[str]]) -> list[str]:
    """One diagnostic line per source whose set differs from the reference."""
    reference = sources[DOC_TYPE_REFERENCE]
    problems = []
    for name, declared in sources.items():
        if name == DOC_TYPE_REFERENCE:
            continue
        missing = sorted(reference - declared)
        extra = sorted(declared - reference)
        if missing or extra:
            problems.append(
                f"{name}: missing {missing} / extra {extra} "
                f"(reference {DOC_TYPE_REFERENCE} = {sorted(reference)})"
            )
    return problems


class TestDocumentTypeDeclarations(unittest.TestCase):
    """MR-34 / NF-3 O3 — the document-type axis is declared in several places on
    purpose. This suite proves those declarations still agree; it never feeds a
    derived value back into any validator."""

    def test_declarations_agree_across_independent_sources(self):
        sources = _document_type_sources()
        self.assertEqual(tuple(sources), DOC_TYPE_SOURCES)
        problems = _document_type_divergences(sources)
        self.assertEqual(
            problems, [], "document-type declarations diverged:\n" + "\n".join(problems)
        )
        self.assertEqual(
            sorted(sources[DOC_TYPE_REFERENCE]), ["adventurous", "consulting", "professional"]
        )

    def test_baseline_manifest_is_four_families_by_three_types(self):
        keys = set(baseline_verifier._EXPECTED_BASELINE_KEYS)
        self.assertEqual(len(keys), 12)
        families: dict[str, set[str]] = {}
        for key in keys:
            family, _, doc_type = key.rpartition("-")
            families.setdefault(family, set()).add(doc_type)
        self.assertEqual(
            sorted(families), ["analyst", "pitch-deck", "preview", "preview-analyst"]
        )
        for family, declared in families.items():
            with self.subTest(family=family):
                self.assertEqual(declared, set(palette_identity.DOCUMENT_TYPES))
        null_keys = set(baseline_verifier._EXPECTED_NULL_KEYS)
        non_null_keys = set(baseline_verifier._EXPECTED_NON_NULL_KEYS)
        self.assertEqual(null_keys & non_null_keys, set())
        self.assertEqual(null_keys | non_null_keys, keys)
        self.assertEqual(
            _artifact_doc_types(null_keys), {"consulting"}, "null contract is consulting-only"
        )
        generated = {Path(path).stem: Path(path).name for path in baseline_generator.ARTIFACTS}
        self.assertEqual(set(generated), keys)
        self.assertEqual(generated, dict(baseline_suite.EXPECTED_ARTIFACTS))

    def test_cross_check_flags_every_divergent_source(self):
        base = _document_type_sources()
        for name in DOC_TYPE_SOURCES:
            if name == DOC_TYPE_REFERENCE:
                continue
            with self.subTest(source=name, mutation="drop-consulting"):
                mutated = dict(base)
                mutated[name] = base[name] - {"consulting"}
                problems = _document_type_divergences(mutated)
                self.assertTrue(any(p.startswith(f"{name}:") for p in problems), problems)
                self.assertIn("consulting", " ".join(problems))
            with self.subTest(source=name, mutation="add-editorial"):
                mutated = dict(base)
                mutated[name] = base[name] | {"editorial"}
                problems = _document_type_divergences(mutated)
                self.assertTrue(any(p.startswith(f"{name}:") for p in problems), problems)
                self.assertIn("editorial", " ".join(problems))
        with self.subTest(source=DOC_TYPE_REFERENCE, mutation="add-editorial"):
            mutated = dict(base)
            mutated[DOC_TYPE_REFERENCE] = base[DOC_TYPE_REFERENCE] | {"editorial"}
            problems = _document_type_divergences(mutated)
            self.assertEqual(len(problems), len(DOC_TYPE_SOURCES) - 1, problems)

    def test_live_module_mutation_is_detected_and_restored(self):
        original = palette_identity.CSS_FILES
        try:
            setattr(
                palette_identity, "CSS_FILES", {**original, "editorial": "tokens-editorial.css"}
            )
            problems = _document_type_divergences(_document_type_sources())
        finally:
            setattr(palette_identity, "CSS_FILES", original)
        self.assertTrue(
            any(p.startswith("validate_palette_identity.CSS_FILES:") for p in problems), problems
        )
        self.assertIn("editorial", " ".join(problems))
        self.assertEqual(_document_type_divergences(_document_type_sources()), [])

    def test_non_literal_structure_declaration_is_rejected(self):
        with _TempDir("mr34_literal_") as tmp:
            fake = tmp / "validate_structure.py"
            fake.write_text(
                "def check():\n    expected_keys = sorted(['professional.light'])\n",
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError) as ctx:
                _literal_assignment(fake, "expected_keys")
            self.assertIn("no longer a literal declaration", str(ctx.exception))

    def test_palette_axis_is_a_strict_subset_of_document_types(self):
        palettes = frozenset(compat.SUPPORTED_PALETTES)
        doc_types = frozenset(palette_identity.DOCUMENT_TYPES)
        self.assertEqual(sorted(palettes), ["adventurous", "professional"])
        self.assertTrue(palettes < doc_types)
        self.assertEqual(sorted(doc_types - palettes), ["consulting"])
        with self.assertRaises(ValueError):
            compat.validate_palette("consulting")


# ---------------------------------------------------------------- baseline emitter


def _git_head() -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return proc.stdout.strip() or "unknown"


def emit_baseline(force: bool = False) -> int:
    """Regenerate the frozen fixture from the pre-unification adapter.

    The fixture is the *independent* side of the comparison: it is produced by
    ``build.css_value`` once, committed as bytes, and never recomputed by test 19.
    Regeneration is an explicit, reviewed act — never part of a test run.
    """
    if FIXTURE_PATH.exists() and not force:
        print(f"refusing to overwrite {FIXTURE_PATH} without --force")
        return 1

    cells_raw = live_cells()
    cells: dict[str, dict[str, str]] = {}
    for cell in CELLS:
        cells[cell] = {name: build.css_value(cells_raw[cell][name]) for name in sorted(cells_raw[cell])}

    digest = fingerprint(cells)
    document = {
        "__meta__": {
            "generated_from_commit": _git_head(),
            "generated_by": "python build/test_pipeline.py --emit-baseline",
            "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "serializer": BASELINE_SERIALIZER,
            "cells": list(CELLS),
            "declarations_per_cell": TOKENS_PER_CELL,
            "instances": sum(len(cells[cell]) for cell in CELLS),
            "fingerprint_sha256": digest,
        },
        "cells": cells,
    }

    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    FIXTURE_PATH.write_text(payload, encoding="utf-8")

    print(f"wrote {FIXTURE_PATH} ({len(payload.encode('utf-8'))} bytes)")
    print(f"instances: {document['__meta__']['instances']} ({len(CELLS)} cells x {TOKENS_PER_CELL})")
    print(f"fingerprint_sha256: {digest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M8.1 pipeline / serializer regression suite")
    parser.add_argument("--emit-baseline", action="store_true", help="regenerate the frozen fixture")
    parser.add_argument("--force", action="store_true", help="with --emit-baseline: overwrite")
    args, rest = parser.parse_known_args(argv)
    if args.emit_baseline:
        return emit_baseline(force=args.force)
    unittest.main(argv=[sys.argv[0]] + rest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
