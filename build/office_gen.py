#!/usr/bin/env python3
"""Office (OOXML) theme emitter (extracted from build.py, M8.3).

Values go through the canonical serializer, never through raw string building.
"""

try:  # script mode: build/ is on sys.path
    from css_gen import serialize_css_value
except ModuleNotFoundError as exc:  # repo-root mode: build is a namespace pkg
    if exc.name != "css_gen":
        raise
    from build.css_gen import serialize_css_value


def emit_office_theme(tokens: dict[str, dict]) -> str:
    """OOXML <a:clrScheme> + <a:fontScheme> block for .potx / .dotx themes."""
    def hexof(name: str) -> str:
        return serialize_css_value(tokens[name]["$value"], name).lstrip("#").upper()

    mapping = [
        ("dk1", "text.primary"),
        ("lt1", "surface.raised"),
        ("dk2", "brand.active"),
        ("lt2", "surface.base"),
        ("accent1", "brand.primary"),
        ("accent2", "brand.hover"),
        ("accent3", "status.success"),
        ("accent4", "status.warning"),
        ("accent5", "status.danger"),
        ("accent6", "color.sage.500"),
        ("hlink", "text.link"),
        ("folHlink", "color.olive.500"),
    ]
    clr = "\n".join(
        f'      <a:{slot}><a:srgbClr val="{hexof(tok)}"/></a:{slot}>' for slot, tok in mapping
    )
    heading = serialize_css_value(tokens["type.family.heading"]["$value"], "type.family.heading").split(",")[0].strip("'")
    body = serialize_css_value(tokens["type.family.body"]["$value"], "type.family.body").split(",")[0].strip("'")
    return f"""<!-- Signal — paste into ppt/theme/theme1.xml (generated) -->
<a:clrScheme name="Signal">
{clr}
</a:clrScheme>
<a:fontScheme name="Signal">
  <a:majorFont>
    <a:latin typeface="{heading}"/>
    <a:ea typeface=""/>
    <a:cs typeface=""/>
  </a:majorFont>
  <a:minorFont>
    <a:latin typeface="{body}"/>
    <a:ea typeface=""/>
    <a:cs typeface=""/>
  </a:minorFont>
</a:fontScheme>
"""
