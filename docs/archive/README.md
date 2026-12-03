# `docs/archive/` — historical sources kept byte-for-byte

This directory holds source files that are **retained for provenance only**. They are
not build modules, not importable from `build/`, and not executed by any script, test,
gate, or CI job.

## `atlas_v0.py`

The pre-v0.13 atlas deck: 715 lines, 17 slides, the composition that catalogued the
57-shape library in `build/shapes.py`. It was created on 2026-11-25 (commit `33eccda`,
release v0.13.0) as a byte-exact copy of `build/atlas.py` at v0.12 (`f1a180d`), and it
was never modified after that copy.

- **sha256** `640836fc3f67ed012d6abc0a571fa9699c530dcbfb69872f1f660eb51b6b12c4`
- **git blob** `1642e5943a8a731861f2543b3f0a51fefe47e224` (identical to `f1a180d:build/atlas.py`)
- **size** 42,546 bytes

### Why it is archived rather than deleted or kept in `build/`

Keeping it in `build/` made a dead module *runnable*: its `__main__` block writes
`examples/atlas-<palette>.pptx` and `examples/preview-atlas-<palette>.html`, the same
four filenames as the active atlas, which `test_F3T22_atlas_artifacts_untouched` pins.
By v0.14 those calls also no longer forward the palette, so a stray run would have
overwritten pinned evidence with a 17-slide professional-coloured deck.

Deleting it would have discarded a working-tree copy that three documents point at.
Relocating it preserves the bytes and removes the hazard at the same time: from this
path the module cannot resolve `import analyst` (there is no `docs/build/`), so it
fails before it can render anything.

### Rules for this file

- **Do not edit it**, including adding a header or note. Byte identity with the v0.12
  source is the reason it exists. If it ever needs annotating, annotate *here* instead.
- **Do not move it back into `build/`.** CI enforces the split: a step in
  `.github/workflows/validate.yml` fails if `build/atlas_v0.py` exists.
- The active atlas is `build/atlas.py` (nine client reference layouts, 20 slides).

Recovery, if the working copy is ever lost:

```bash
git show f1a180d:build/atlas.py > docs/archive/atlas_v0.py   # sha256 640836fc…
```
