#!/usr/bin/env python3
"""Resolved-token JSON emitter (extracted from build.py, M8.3)."""

import json


def emit_json(built: dict[str, dict]) -> str:
    """Serialise every built cell as ``{cell: {token: $value}}``, 2-space indent."""
    return json.dumps(
        {k: {n: v.get("$value") for n, v in t.items()} for k, t in built.items()},
        indent=2,
        ensure_ascii=False,
    )
