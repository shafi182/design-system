#!/usr/bin/env python3
"""Regression tests for deterministic baseline artifact resolution."""

import contextlib
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BUILD_DIR = Path(__file__).resolve().parent
REPO_ROOT = BUILD_DIR.parent
MODULE_PATH = BUILD_DIR / "verify_baselines.py"

# Independent of the production resolver: the manifest must name exactly these
# artifacts.  This table is deliberately explicit so a resolver regression
# cannot make the integrity test pass by changing both sides of the assertion.
EXPECTED_ARTIFACTS = {
    "pitch-deck-professional": "pitch-deck-professional.pptx",
    "pitch-deck-adventurous": "pitch-deck-adventurous.pptx",
    "pitch-deck-consulting": "pitch-deck-consulting.pptx",
    "analyst-professional": "analyst-professional.pptx",
    "analyst-adventurous": "analyst-adventurous.pptx",
    "analyst-consulting": "analyst-consulting.pptx",
    "preview-professional": "preview-professional.html",
    "preview-adventurous": "preview-adventurous.html",
    "preview-consulting": "preview-consulting.html",
    "preview-analyst-professional": "preview-analyst-professional.html",
    "preview-analyst-adventurous": "preview-analyst-adventurous.html",
    "preview-analyst-consulting": "preview-analyst-consulting.html",
}

EXPECTED_NULL_KEYS = frozenset(
    {
        "pitch-deck-consulting",
        "analyst-consulting",
        "preview-consulting",
        "preview-analyst-consulting",
    }
)
EXPECTED_NON_NULL_KEYS = frozenset(EXPECTED_ARTIFACTS) - EXPECTED_NULL_KEYS


def _load_verifier():
    spec = importlib.util.spec_from_file_location(
        "verify_baselines_under_test", MODULE_PATH
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verifier = _load_verifier()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_manifest(root: Path, entries: dict) -> Path:
    path = root / "baselines.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _make_examples(root: Path) -> Path:
    examples = root / "examples"
    examples.mkdir()
    return examples


def _write_valid_manifest(root: Path, overrides: dict | None = None) -> Path:
    """Create a contract-valid manifest with eight real artifacts."""
    examples = _make_examples(root)
    entries = {}
    for key in sorted(EXPECTED_NON_NULL_KEYS):
        artifact = examples / EXPECTED_ARTIFACTS[key]
        artifact.write_bytes(f"{key}-bytes".encode("utf-8"))
        entries[key] = _sha256_bytes(artifact.read_bytes())
    for key in sorted(EXPECTED_NULL_KEYS):
        entries[key] = None
    if overrides:
        entries.update(overrides)
    return _write_manifest(root, entries)


def _create_symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        raise unittest.SkipTest(f"symlink creation unsupported: {exc}") from exc


class ArtifactResolutionTests(unittest.TestCase):
    def test_analyst_adventurous_resolves_to_pptx(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = _make_examples(Path(tmp))
            pptx = examples / "analyst-adventurous.pptx"
            html = examples / "preview-analyst-adventurous.html"
            pptx.write_bytes(b"pptx-bytes")
            html.write_bytes(b"html-bytes")

            resolved = verifier.resolve_artifact("analyst-adventurous", examples)

            self.assertEqual(resolved, pptx.resolve())
            self.assertFalse(resolved.is_symlink())

    def test_html_preview_cannot_be_selected_for_analyst_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = _make_examples(Path(tmp))
            html = examples / "preview-analyst-adventurous.html"
            pptx = examples / "analyst-adventurous.pptx"
            html.write_bytes(b"html-bytes")
            pptx.write_bytes(b"pptx-bytes")

            resolved = verifier.resolve_artifact("analyst-adventurous", examples)

            self.assertEqual(resolved.name, "analyst-adventurous.pptx")
            self.assertNotEqual(resolved, html.resolve())

    def test_resolution_does_not_depend_on_enumeration_order(self):
        for first in ("pptx", "html"):
            with self.subTest(first=first):
                with tempfile.TemporaryDirectory() as tmp:
                    examples = _make_examples(Path(tmp))
                    pptx = examples / "analyst-adventurous.pptx"
                    html = examples / "preview-analyst-adventurous.html"
                    created = [pptx, html] if first == "pptx" else [html, pptx]
                    for path in created:
                        path.write_bytes(path.name.encode("utf-8"))

                    resolved = verifier.resolve_artifact(
                        "analyst-adventurous", examples
                    )

                    self.assertEqual(resolved, pptx.resolve())
                    self.assertEqual(resolved.name, "analyst-adventurous.pptx")

    def test_missing_expected_artifact_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)
            (root / "examples" / "analyst-adventurous.pptx").unlink()

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("expected artifact not found", text)
            self.assertIn("analyst-adventurous.pptx", text)

    def test_directory_artifact_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = _make_examples(Path(tmp))
            (examples / "analyst-adventurous.pptx").mkdir()

            with self.assertRaisesRegex(ValueError, "not a regular file"):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def _make_symlink(self, link: Path, target: Path) -> None:
        _create_symlink(link, target)

    def test_symlink_to_outside_artifact_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            examples = _make_examples(root)
            outside = root / "outside.bin"
            outside.write_bytes(b"outside-bytes")
            link = examples / "analyst-adventurous.pptx"
            self._make_symlink(link, outside)

            with self.assertRaisesRegex(ValueError, "symlink"):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def test_symlink_inside_artifact_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = _make_examples(Path(tmp))
            target = examples / "real-analyst-adventurous.pptx"
            target.write_bytes(b"pptx-bytes")
            link = examples / "analyst-adventurous.pptx"
            self._make_symlink(link, target)

            with self.assertRaisesRegex(ValueError, "symlink"):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def test_symlinked_examples_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "analyst-adventurous.pptx").write_bytes(b"outside-bytes")
            examples = root / "examples"
            self._make_symlink(examples, outside)

            with self.assertRaisesRegex(ValueError, "directory must not be a symlink"):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def test_symlinked_parent_component_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            examples = real / "examples"
            examples.mkdir(parents=True)
            (examples / "analyst-adventurous.pptx").write_bytes(b"pptx-bytes")
            link = root / "link"
            self._make_symlink(link, real)

            with self.assertRaisesRegex(ValueError, "symlinked path components"):
                verifier.resolve_artifact("analyst-adventurous", link / "examples")

    def test_missing_examples_directory_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = Path(tmp) / "examples"

            with self.assertRaisesRegex(
                FileNotFoundError, "artifact directory not found"
            ):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def test_examples_path_that_is_a_file_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            examples = Path(tmp) / "examples"
            examples.write_bytes(b"not-a-directory")

            with self.assertRaisesRegex(ValueError, "not a directory"):
                verifier.resolve_artifact("analyst-adventurous", examples)

    def test_invalid_key_forms_are_rejected(self):
        invalid_keys = (
            "",
            ".",
            "..",
            "../bad",
            "a/b",
            "a\\b",
            "unknown-artifact",
            "analyst-",
            "preview-",
            "pitch-deck-",
            "preview-analyst-",
        )
        for key in invalid_keys:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "invalid baseline key"):
                    verifier.expected_artifact_name(key)

    def test_ambiguous_artifact_rules_are_rejected(self):
        overlapping_rules = (
            ("preview-", ".html"),
            ("preview-analyst-", ".html"),
        )
        with mock.patch.object(verifier, "_ARTIFACT_RULES", overlapping_rules):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                verifier.expected_artifact_name("preview-analyst-x")


class ManifestVerificationTests(unittest.TestCase):
    def test_invalid_null_keys_fail_before_skip(self):
        invalid_keys = (
            "../bad",
            "analyst-",
            "preview-",
            "pitch-deck-",
            "preview-analyst-",
        )
        for key in invalid_keys:
            with self.subTest(key=key):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    _make_examples(root)
                    manifest = _write_manifest(root, {key: None})

                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        result = verifier.verify_baselines(manifest)

                    text = output.getvalue()
                    self.assertEqual(result, 1, text)
                    self.assertIn("invalid baseline key", text)
                    self.assertNotIn("baseline not available", text)

    def test_valid_null_key_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 0, text)
            self.assertIn("baseline not available (skipped)", text)
            self.assertIn("PASS: All 8 baseline(s) verified", text)

    def test_empty_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = _write_manifest(Path(tmp), {})

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("manifest is empty", text)
            self.assertNotIn("PASS:", text)

    def test_all_null_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries = {key: None for key in EXPECTED_ARTIFACTS}
            manifest = _write_manifest(Path(tmp), entries)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("no non-null baseline entries", text)
            self.assertNotIn("PASS:", text)

    def test_verifier_rejects_symlinked_examples_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries: dict[str, str | None] = {
                key: "0" * 64 for key in EXPECTED_NON_NULL_KEYS
            }
            entries.update({key: None for key in EXPECTED_NULL_KEYS})
            manifest = _write_manifest(root, entries)
            outside = root / "outside"
            outside.mkdir()
            (outside / "analyst-adventurous.pptx").write_bytes(b"outside-bytes")
            _create_symlink(root / "examples", outside)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("directory must not be a symlink", text)
            self.assertNotIn("PASS:", text)

    def test_missing_expected_null_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)
            entries = json.loads(manifest.read_text(encoding="utf-8"))
            del entries["analyst-consulting"]
            _write_manifest(root, entries)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("missing expected null baseline keys", text)
            self.assertIn("analyst-consulting", text)

    def test_unexpected_null_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)
            entries = json.loads(manifest.read_text(encoding="utf-8"))
            entries["analyst-unexpected"] = None
            _write_manifest(root, entries)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("unexpected null baseline keys", text)
            self.assertIn("analyst-unexpected", text)

    def test_current_manifest_with_four_nulls_and_eight_artifacts_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 0, text)
            self.assertEqual(text.count("✓"), 8, text)
            self.assertEqual(text.count("⊘"), 4, text)
            self.assertIn("PASS: All 8 baseline(s) verified", text)

    def test_invalid_utf8_manifest_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "baselines.json"
            manifest.write_bytes(b"\xff\xfe\x00")

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                try:
                    result = verifier.verify_baselines(manifest)
                except UnicodeDecodeError as exc:
                    self.fail(f"uncaught UnicodeDecodeError: {exc}")

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("Cannot read baseline manifest", text)
            self.assertNotIn("Traceback", text)

    def test_uppercase_sha256_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)
            artifact = root / "examples" / "analyst-adventurous.pptx"
            entries = json.loads(manifest.read_text(encoding="utf-8"))
            entries["analyst-adventurous"] = _sha256_bytes(
                artifact.read_bytes()
            ).upper()
            _write_manifest(root, entries)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 0, text)
            self.assertNotIn("hash mismatch", text)

    def test_invalid_hash_length_or_characters_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = _write_valid_manifest(root)
            valid = _sha256_bytes(
                (root / "examples" / "analyst-adventurous.pptx").read_bytes()
            )
            base_entries = json.loads(manifest.read_text(encoding="utf-8"))
            invalid_hashes = (
                valid[:-1],
                valid + "0",
                "g" * 64,
                valid[:-1] + "g",
            )
            for expected_hash in invalid_hashes:
                with self.subTest(expected_hash=expected_hash):
                    entries = dict(base_entries)
                    entries["analyst-adventurous"] = expected_hash
                    _write_manifest(root, entries)
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        result = verifier.verify_baselines(manifest)

                    text = output.getvalue()
                    self.assertEqual(result, 1, text)
                    self.assertIn("invalid baseline hash", text)

    def test_non_object_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "baselines.json"
            manifest.write_text("[]", encoding="utf-8")

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("must be a JSON object", text)

    def test_malformed_json_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "baselines.json"
            manifest.write_text("{not valid json", encoding="utf-8")

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = verifier.verify_baselines(manifest)

            text = output.getvalue()
            self.assertEqual(result, 1, text)
            self.assertIn("Cannot read baseline manifest", text)


class BaselineManifestTests(unittest.TestCase):
    def test_supported_keys_map_to_explicit_expected_filenames(self):
        for key, filename in EXPECTED_ARTIFACTS.items():
            with self.subTest(key=key):
                self.assertEqual(verifier.expected_artifact_name(key), filename)

    def test_manifest_keys_and_hashes_match_explicit_table(self):
        manifest = json.loads(
            (REPO_ROOT / "baselines.json").read_text(encoding="utf-8")
        )
        self.assertEqual(set(manifest), set(EXPECTED_ARTIFACTS))
        self.assertEqual(
            {key for key, value in manifest.items() if value is None},
            EXPECTED_NULL_KEYS,
        )
        self.assertEqual(
            len([value for value in manifest.values() if value is not None]), 8
        )
        self.assertEqual(
            len(set(EXPECTED_ARTIFACTS.values())), len(EXPECTED_ARTIFACTS)
        )

        for key, filename in EXPECTED_ARTIFACTS.items():
            expected_hash = manifest[key]
            if expected_hash is None:
                continue
            artifact = REPO_ROOT / "examples" / filename
            self.assertTrue(artifact.is_file(), key)
            self.assertEqual(
                _sha256_bytes(artifact.read_bytes()),
                expected_hash,
                f"baseline hash changed for {key}",
            )


if __name__ == "__main__":
    unittest.main()
