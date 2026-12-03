#!/usr/bin/env python3
"""P6 — colour-math test lock for the two WCAG luminance implementations.

``build.build.luminance()`` (via ``srgb_to_lin``) and ``build.docs_gen._luminance()``
are independent copies of the same WCAG 2.x relative-luminance formula. ``docs_gen``
must not import ``build`` (its own module contract), so the duplication is
deliberate — but nothing else pins the two copies to each other. A coefficient or
transfer-function edit on one side would silently change which swatch labels get
dark vs. light text in the generated docs while the contrast gate kept passing.

This module locks that pair:

* every colour token of all six cells (3 palettes x 2 modes) must produce the
  same luminance from both implementations;
* a handful of boundary colours that straddle the 0.04045 transfer-function
  breakpoint must also agree — that is where a wrong divisor (12.92) or offset
  (0.055) shows up first;
* absolute anchors (#FFFFFF -> 1.0, #000000 -> 0.0, monotonicity) so the pair
  cannot drift together into a shared wrong answer.

Reads ``tokens/`` directly (core + component + semantic) and resolves aliases with
the same loader the build uses, so it never depends on generated ``dist/`` files.
Nothing here writes to the repository.

Run: ``python3 build/test_docs_gen.py -v``
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

# build/ on sys.path: ``build`` resolves to build/build.py, ``docs_gen`` to
# build/docs_gen.py (script mode, exactly how the other suites import them).
sys.path.insert(0, str(Path(__file__).parent))

from build import TOKENS, css_value, flatten, load_tree, luminance, resolve_aliases  # noqa: E402
from docs_gen import _luminance  # noqa: E402

CELLS = (
    "professional.light",
    "professional.dark",
    "adventurous.light",
    "adventurous.dark",
    "consulting.light",
    "consulting.dark",
)


def _load_cells() -> dict[str, dict[str, str]]:
    """Resolved ``{cell: {token_name: css_value}}`` for the six semantic cells.

    Mirrors ``build.main()``: semantic file names are ``<palette>.<mode>.tokens.json``,
    and each cell is core + component + its own semantic layer, alias-resolved.
    """
    core = flatten(load_tree(list((TOKENS / "core").glob("*.json"))))
    comp = flatten(load_tree(list((TOKENS / "component").glob("*.json"))))
    paths = {p.stem.replace(".tokens", ""): p
             for p in sorted((TOKENS / "semantic").glob("*.tokens.json"))}
    missing = [c for c in CELLS if c not in paths]
    if missing:
        raise AssertionError(f"semantic cells missing from tokens/semantic: {missing}")

    out: dict[str, dict[str, str]] = {}
    for cell in CELLS:
        merged = resolve_aliases({**core, **flatten(load_tree([paths[cell]])), **comp})
        out[cell] = {name: css_value(node, name) for name, node in merged.items()}
    return out


class TestLuminanceParity(unittest.TestCase):
    """``docs_gen._luminance`` must equal ``build.luminance`` on every token colour."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cells = _load_cells()

    def test_all_six_cells_present(self):
        self.assertEqual(len(self.cells), 6, sorted(self.cells))
        self.assertEqual(tuple(sorted(self.cells)), tuple(sorted(CELLS)))

    def test_every_colour_token_agrees_in_every_cell(self):
        """The lock: 6 cells x every colour-valued token, both implementations."""
        total = 0
        for cell in CELLS:
            values = {n: v for n, v in self.cells[cell].items() if v.startswith("#")}
            with self.subTest(cell=cell):
                # A cell that silently lost its colours would make this test vacuous.
                self.assertGreaterEqual(len(values), 90, f"{cell}: only {len(values)} colour tokens")
                for name, value in values.items():
                    with self.subTest(cell=cell, token=name, value=value):
                        self.assertEqual(
                            _luminance(value), luminance(value),
                            f"{cell} {name} {value}: docs_gen._luminance={_luminance(value)!r} "
                            f"!= build.luminance={luminance(value)!r}",
                        )
                        total += 1
        # 6 cells x ~100 colour tokens; guards against a loader change that
        # quietly empties the loop and turns the lock into a no-op.
        self.assertGreater(total, 500, f"only {total} (cell, token) pairs compared")

    def test_all_cells_share_the_same_colour_names(self):
        """Each cell resolves the same token set — parity must cover the same names."""
        names = {cell: set(n for n, v in vals.items() if v.startswith("#"))
                 for cell, vals in self.cells.items()}
        base = names[CELLS[0]]
        for cell in CELLS[1:]:
            with self.subTest(cell=cell):
                self.assertEqual(names[cell], base, f"{cell}: colour token set differs")

    def test_eight_digit_alpha_colours_agree(self):
        """Alpha colours are truncated to 6 digits by both sides — must match too."""
        found = 0
        for cell in CELLS:
            for name, value in self.cells[cell].items():
                if value.startswith("#") and len(value) == 9:
                    found += 1
                    with self.subTest(cell=cell, token=name, value=value):
                        self.assertEqual(_luminance(value), luminance(value))
        self.assertGreater(found, 0, "expected at least one #RRGGBBAA token in the cells")


class TestTransferFunctionBoundary(unittest.TestCase):
    """Colours straddling the 0.04045 breakpoint — where constant drift shows first."""

    # 10/255 = 0.03922 (linear branch) and 11/255 = 0.04314 (power branch).
    BOUNDARY = (
        "#000000", "#010101", "#0A0A0A", "#0B0B0B", "#0A0B0C", "#0B0C0D",
        "#101010", "#202020", "#808080", "#FEFEFE", "#FFFFFF",
        "#FF0000", "#00FF00", "#0000FF", "#0A0BFF", "#F00A0B", "#123456",
    )

    def test_boundary_colours_agree(self):
        for value in self.BOUNDARY:
            with self.subTest(value=value):
                self.assertEqual(
                    _luminance(value), luminance(value),
                    f"{value}: docs_gen._luminance={_luminance(value)!r} "
                    f"!= build.luminance={luminance(value)!r}",
                )

    def test_breakpoint_side_is_actually_exercised(self):
        """Both sides of 0.04045 must be visited, else the probe proves nothing."""
        def channel(c: int) -> float:
            return c / 255.0
        self.assertLessEqual(channel(10), 0.04045)
        self.assertGreater(channel(11), 0.04045)
        # Sanity: the two branches differ measurably at the breakpoint.
        self.assertGreater(abs(luminance("#0B0B0B") - luminance("#0A0A0A")), 1e-4)


class TestAbsoluteAnchors(unittest.TestCase):
    """Pins both copies to the WCAG definition so they cannot drift together."""

    def test_white_is_one(self):
        self.assertAlmostEqual(luminance("#FFFFFF"), 1.0, places=12)
        self.assertAlmostEqual(_luminance("#FFFFFF"), 1.0, places=12)

    def test_black_is_zero(self):
        self.assertEqual(luminance("#000000"), 0.0)
        self.assertEqual(_luminance("#000000"), 0.0)

    def test_primaries_match_wcag_weights(self):
        """0.2126 / 0.7152 / 0.0722 applied to a fully-linear channel."""
        self.assertAlmostEqual(luminance("#FF0000"), 0.2126, places=12)
        self.assertAlmostEqual(luminance("#00FF00"), 0.7152, places=12)
        self.assertAlmostEqual(luminance("#0000FF"), 0.0722, places=12)
        for value in ("#FF0000", "#00FF00", "#0000FF"):
            with self.subTest(value=value):
                self.assertEqual(_luminance(value), luminance(value))

    def test_grey_is_monotonic(self):
        steps = [f"#{v:02X}{v:02X}{v:02X}" for v in range(0, 256, 17)]
        both = [luminance(s) for s in steps]
        self.assertEqual(both, sorted(both), "luminance must be monotonic in channel value")
        self.assertEqual([_luminance(s) for s in steps], both)


if __name__ == "__main__":
    unittest.main(verbosity=2)
