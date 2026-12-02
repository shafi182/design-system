#!/usr/bin/env python3
"""Tailwind preset emitter (extracted from build.py, M8.3).

Pure string generation: no file I/O, no token loading.
"""

import json

try:  # script mode: build/ is on sys.path
    from css_gen import kebab, var_name
except ModuleNotFoundError as exc:  # repo-root mode: build is a namespace pkg
    if exc.name != "css_gen":
        raise
    from build.css_gen import kebab, var_name


def emit_tailwind(tokens: dict[str, dict]) -> str:
    def pick(prefix: str) -> dict:
        out = {}
        for name, node in tokens.items():
            if not name.startswith(prefix + "."):
                continue
            key = kebab(name[len(prefix) + 1:])
            out[key] = f"var({var_name(name)})"
        return out

    colors = {}
    for name in tokens:
        if name.startswith(("color.", "surface.", "text.", "border.", "brand.", "status.", "overlay.")):
            colors[kebab(name)] = f"var({var_name(name)})"

    theme = {
        "colors": colors,
        "spacing": pick("space"),
        "borderRadius": pick("radius"),
        "boxShadow": pick("shadow"),
        "fontFamily": pick("type.family"),
        "fontSize": pick("type.size"),
        "transitionDuration": pick("duration"),
    }
    body = json.dumps(theme, indent=2)
    return (
        "/** Signal — Tailwind preset (generated, do not edit) */\n"
        "module.exports = {\n"
        "  theme: {\n"
        "    extend: " + body.replace("\n", "\n    ") + "\n"
        "  }\n"
        "};\n"
    )
