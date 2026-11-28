"""Token-tree loading and alias resolution for the Signal design system.

Extracted from ``build/build.py`` (M8.2, PKG-002(a)) so the loader cluster has
one home. Callers pass token paths in; this module defines no path constants.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ALIAS = re.compile(r"^\{([a-zA-Z0-9._-]+)\}$")

# ---------------------------------------------------------------- loading

def deep_merge(base: dict, add: dict) -> dict:
    out = dict(base)
    for k, v in add.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_tree(paths: list[Path]) -> dict:
    tree: dict = {}
    for p in sorted(paths):
        with p.open(encoding="utf-8") as fh:
            tree = deep_merge(tree, json.load(fh))
    return tree


def is_token(node) -> bool:
    return isinstance(node, dict) and "$value" in node


def flatten(tree: dict, prefix: str = "") -> dict[str, dict]:
    """Walk the token tree, returning {dotted.name: node} for every token."""
    out: dict[str, dict] = {}
    for key, val in tree.items():
        if key.startswith("$"):
            continue
        path = f"{prefix}.{key}" if prefix else key
        if is_token(val):
            out[path] = val
        elif isinstance(val, dict):
            out.update(flatten(val, path))
    return out


# ---------------------------------------------------------------- resolving

def resolve_aliases(tokens: dict[str, dict]) -> dict[str, dict]:
    resolved: dict[str, dict] = {}
    stack: list[str] = []

    def resolve(name: str):
        if name in resolved:
            return resolved[name]
        if name not in tokens:
            raise KeyError(f"alias target not found: {{{name}}}")
        if name in stack:
            raise KeyError("alias cycle: " + " -> ".join(stack + [name]))
        stack.append(name)
        node = dict(tokens[name])
        value = node["$value"]
        if isinstance(value, str):
            m = ALIAS.match(value.strip())
            if m:
                target = resolve(m.group(1))
                node["$value"] = target["$value"]
                node.setdefault("$type", target.get("$type"))
                node["$alias"] = m.group(1)
        elif isinstance(value, dict) and "value" in value and "unit" in value:
            pass
        stack.pop()
        resolved[name] = node
        return node

    for name in tokens:
        resolve(name)
    return resolved
