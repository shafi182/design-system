#!/usr/bin/env python3
"""TypeScript token-name emitter (extracted from build.py, M8.3).

Pure string generation: no file I/O, no token loading.
"""

try:  # script mode: build/ is on sys.path
    from css_gen import var_name
except ModuleNotFoundError as exc:  # repo-root mode: build is a namespace pkg
    if exc.name != "css_gen":
        raise
    from build.css_gen import var_name


def emit_ts(tokens: dict[str, dict]) -> str:
    lines = ["/** Signal — token names (generated, do not edit) */", ""]
    lines.append("export const tokens = {")
    for name in sorted(tokens):
        lines.append(f"  '{name}': 'var({var_name(name)})',")
    lines.append("} as const;")
    lines.append("")
    lines.append("export type TokenName = keyof typeof tokens;")
    lines.append("")
    return "\n".join(lines)
