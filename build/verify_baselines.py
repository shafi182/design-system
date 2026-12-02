#!/usr/bin/env python3
"""
M7.1 — Verify SHA-256 baselines against current artifacts.

Usage:
  python3 build/verify_baselines.py [--baseline baselines.json]

Verifies:
  - All baseline hashes match current artifacts
  - No unexpected files present
  - Token parity across all 6 palette/appearance combinations

Exit code:
  0 if all checks pass
  1 if any check fails
"""

import hashlib
import json
import re
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hash of file."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def artifact_key(path: str) -> str:
    """Extract key name from artifact path."""
    name = Path(path).stem
    return name


_ARTIFACT_RULES = (
    # Keys encode their artifact family.  `preview-*` keys (including
    # `preview-analyst-*`) are HTML; `pitch-deck-*` and `analyst-*` are PPTX.
    # Keep these rules mutually exclusive; ambiguous keys are rejected below.
    ("preview-", ".html"),
    ("pitch-deck-", ".pptx"),
    ("analyst-", ".pptx"),
)
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_KEY_SUFFIX_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")

# Explicit M7.1 baseline contract.  This is deliberately a key-by-key
# contract, not a generic minimum-count rule: the manifest must contain
# exactly these 12 keys, with exactly the four authorized null entries and
# eight non-null artifacts.
_EXPECTED_NULL_KEYS = frozenset(
    {
        "pitch-deck-consulting",
        "analyst-consulting",
        "preview-consulting",
        "preview-analyst-consulting",
    }
)
_EXPECTED_NON_NULL_KEYS = frozenset(
    {
        "pitch-deck-professional",
        "pitch-deck-adventurous",
        "analyst-professional",
        "analyst-adventurous",
        "preview-professional",
        "preview-adventurous",
        "preview-analyst-professional",
        "preview-analyst-adventurous",
    }
)
_EXPECTED_BASELINE_KEYS = _EXPECTED_NULL_KEYS | _EXPECTED_NON_NULL_KEYS


def _artifact_suffix(key: str) -> str:
    """Return the artifact suffix for a fully validated baseline key."""
    if not isinstance(key, str) or not key:
        raise ValueError(f"invalid baseline key {key!r}: key must be a non-empty string")
    if "/" in key or "\\" in key or key in {".", ".."}:
        raise ValueError(
            f"invalid baseline key {key!r}: path separators or dot segments are not allowed"
        )

    matches = [
        (prefix, suffix)
        for prefix, suffix in _ARTIFACT_RULES
        if key.startswith(prefix)
    ]
    if len(matches) != 1:
        raise ValueError(
            f"invalid baseline key {key!r}: expected exactly one artifact naming rule"
        )

    prefix, suffix = matches[0]
    variant = key[len(prefix):]
    if not _KEY_SUFFIX_RE.fullmatch(variant):
        raise ValueError(
            f"invalid baseline key {key!r}: suffix after {prefix!r} must be "
            "non-empty alphanumeric/hyphen segments"
        )
    return suffix


def expected_artifact_name(key: str) -> str:
    """Return the exact artifact filename for a baseline key."""
    return f"{key}{_artifact_suffix(key)}"


def _validate_expected_hash(key: str, expected_hash: str) -> str:
    if (
        not isinstance(expected_hash, str)
        or len(expected_hash) != 64
        or any(ch not in _HEX_DIGITS for ch in expected_hash)
    ):
        raise ValueError(
            f"invalid baseline hash for {key!r}: expected 64 hexadecimal characters"
        )
    return expected_hash.lower()


def _resolve_artifact_directory(search_dir: Path) -> Path:
    """Return the real examples directory without following a directory symlink."""
    if search_dir.is_symlink():
        raise ValueError(
            f"expected artifact directory must not be a symlink: {search_dir}"
        )
    if not search_dir.exists():
        raise FileNotFoundError(
            f"expected artifact directory not found: {search_dir}"
        )
    if not search_dir.is_dir():
        raise ValueError(
            f"expected artifact directory is not a directory: {search_dir}"
        )
    resolved = search_dir.resolve()
    if resolved != search_dir.absolute():
        raise ValueError(
            "expected artifact directory must not traverse symlinked path "
            f"components: {search_dir}"
        )
    return resolved


def resolve_artifact(key: str, search_dir: Path) -> Path:
    """Resolve a baseline key to its exact artifact path, without globbing."""
    expected_name = expected_artifact_name(key)
    search_dir = _resolve_artifact_directory(search_dir)
    artifact_path = search_dir / expected_name
    if artifact_path.is_symlink():
        raise ValueError(f"expected artifact must not be a symlink: {artifact_path}")
    if not artifact_path.exists():
        raise FileNotFoundError(f"expected artifact not found: {artifact_path}")
    if not artifact_path.is_file():
        raise ValueError(f"expected artifact is not a regular file: {artifact_path}")
    if artifact_path.resolve().parent != search_dir:
        raise ValueError(
            f"expected artifact is outside {search_dir}: {artifact_path}"
        )
    return artifact_path


def _validate_manifest_contract(baselines: dict) -> list[tuple[str, str]]:
    """Validate the explicit baseline manifest contract."""
    if not baselines:
        return [("manifest", "baseline manifest is empty")]

    failures = []
    actual_keys = set(baselines)
    missing_keys = _EXPECTED_BASELINE_KEYS - actual_keys
    unexpected_keys = actual_keys - _EXPECTED_BASELINE_KEYS
    if missing_keys:
        failures.append(
            (
                "manifest",
                f"missing baseline keys: {', '.join(sorted(missing_keys))}",
            )
        )
    if unexpected_keys:
        failures.append(
            (
                "manifest",
                f"unexpected baseline keys: {', '.join(sorted(unexpected_keys))}",
            )
        )

    null_keys = {key for key, value in baselines.items() if value is None}
    missing_null_keys = _EXPECTED_NULL_KEYS - null_keys
    unexpected_null_keys = null_keys - _EXPECTED_NULL_KEYS
    if missing_null_keys:
        failures.append(
            (
                "manifest",
                "missing expected null baseline keys: "
                f"{', '.join(sorted(missing_null_keys))}",
            )
        )
    if unexpected_null_keys:
        failures.append(
            (
                "manifest",
                "unexpected null baseline keys: "
                f"{', '.join(sorted(unexpected_null_keys))}",
            )
        )

    non_null_count = len(baselines) - len(null_keys)
    if non_null_count == 0:
        failures.append(("manifest", "no non-null baseline entries"))
    elif non_null_count != len(_EXPECTED_NON_NULL_KEYS):
        failures.append(
            (
                "manifest",
                f"expected {len(_EXPECTED_NON_NULL_KEYS)} non-null baseline "
                f"entries, found {non_null_count}",
            )
        )
    return failures


def verify_baselines(baseline_file: Path) -> int:
    """Verify all baselines. Returns 0 if pass, 1 if fail."""
    repo_root = baseline_file.parent
    
    if not baseline_file.exists():
        print(f"✗ Baseline file not found: {baseline_file}")
        return 1
    
    try:
        baselines = json.loads(baseline_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"✗ Cannot read baseline manifest: {exc}")
        return 1
    if not isinstance(baselines, dict):
        print("✗ Baseline manifest must be a JSON object")
        return 1

    failures = _validate_manifest_contract(baselines)
    success_count = 0
    
    print("Verifying baselines:")
    print()

    for key, reason in failures:
        print(f"✗ {key} — {reason}")
    
    for key, expected_hash in baselines.items():
        try:
            _artifact_suffix(key)
        except ValueError as exc:
            print(f"✗ {key} — {exc}")
            failures.append((key, str(exc)))
            continue

        if expected_hash is None:
            print(f"⊘ {key} — baseline not available (skipped)")
            continue

        try:
            expected_hash = _validate_expected_hash(key, expected_hash)
            artifact_path = resolve_artifact(key, repo_root / "examples")
        except (ValueError, OSError) as exc:
            print(f"✗ {key} — {exc}")
            failures.append((key, str(exc)))
            continue
        
        # Compute hash
        try:
            current_hash = sha256_file(artifact_path)
            if current_hash == expected_hash:
                print(f"✓ {key}")
                print(f"  {current_hash}")
                success_count += 1
            else:
                print(f"✗ {key} — hash mismatch")
                print(f"  Expected: {expected_hash}")
                print(f"  Got:      {current_hash}")
                failures.append((key, "hash mismatch"))
        except Exception as e:
            print(f"✗ {key} — error computing hash: {e}")
            failures.append((key, str(e)))
    
    print()
    
    if failures:
        print(f"FAIL: {len(failures)} verification(s) failed")
        for key, reason in failures:
            print(f"  - {key}: {reason}")
        return 1
    else:
        print(f"PASS: All {success_count} baseline(s) verified")
        return 0


def verify_token_parity() -> int:
    """Verify token parity across all palettes. Returns 0 if pass, 1 if fail."""
    import sys
    
    print("\nVerifying token parity:")
    print()
    
    repo_root = Path(__file__).parent.parent
    all_pass = True
    
    for pal in ["professional", "adventurous", "consulting"]:
        for app in ["light", "dark"]:
            token_file = repo_root / f"tokens/semantic/{pal}.{app}.tokens.json"
            
            if not token_file.exists():
                print(f"✗ {pal}.{app} — token file not found")
                all_pass = False
                continue
            
            try:
                tokens = json.loads(token_file.read_text())
                
                def count_tokens(d):
                    total = 0
                    for k, v in d.items():
                        if isinstance(v, dict):
                            if "$value" in v:
                                total += 1
                            else:
                                total += count_tokens(v)
                    return total
                
                count = count_tokens(tokens)
                if count == 32:
                    print(f"✓ {pal:12} {app:5}: {count} tokens")
                else:
                    print(f"✗ {pal:12} {app:5}: {count} tokens (expected 32)")
                    all_pass = False
            except Exception as e:
                print(f"✗ {pal:12} {app:5}: ERROR — {e}")
                all_pass = False
    
    print()
    
    if all_pass:
        print("PASS: All palette/appearance combinations verified (32 tokens each)")
        return 0
    else:
        print("FAIL: Token parity check failed")
        return 1


def main():
    baseline_file = Path("baselines.json")
    
    # Parse args
    if len(sys.argv) > 1:
        if sys.argv[1] == "--baseline" and len(sys.argv) > 2:
            baseline_file = Path(sys.argv[2])
    
    repo_root = baseline_file.parent if baseline_file.is_absolute() else Path(__file__).parent.parent
    baseline_file = repo_root / baseline_file if not baseline_file.is_absolute() else baseline_file
    
    # Run checks
    baseline_check = verify_baselines(baseline_file)
    parity_check = verify_token_parity()
    
    # Exit with failure if any check failed
    sys.exit(max(baseline_check, parity_check))


if __name__ == "__main__":
    main()
