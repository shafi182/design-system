#!/usr/bin/env python3
"""HTML documentation emitter (extracted from build.py, M8.3).

The footer string is pinned by OD-4: it must stay byte-for-byte identical.
"""

try:  # script mode: build/ is on sys.path
    from css_gen import serialize_css_value
except ModuleNotFoundError as exc:  # repo-root mode: build is a namespace pkg
    if exc.name != "css_gen":
        raise
    from build.css_gen import serialize_css_value


def _luminance(hex_color: str) -> float:
    """WCAG relative luminance; mirrors build.luminance (docs_gen must not import build)."""
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    h = hex_color.lstrip("#")[:6]
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def emit_docs(light: dict, dark: dict, label: str = "navy / teal / sage / olive / ivory") -> str:
    def swatches(tokens, prefix):
        rows = []
        for name in sorted(tokens):
            if not name.startswith(prefix + "."):
                continue
            val = serialize_css_value(tokens[name]["$value"], name)
            if not val.startswith("#"):
                continue
            fg = "#12304F" if _luminance(val) > 0.45 else "#FFFFFF"
            rows.append(
                f'<div class="sw"><div class="chip" style="background:{val};color:{fg}">'
                f'<span>{name}</span><span>{val}</span></div></div>'
            )
        return "\n".join(rows)

    def type_rows(tokens):
        rows = []
        for key in ["display", "h1", "h2", "h3", "h4", "body-lg", "body", "body-sm", "caption", "label"]:
            name = f"type.size.{key}"
            if name in tokens:
                size = serialize_css_value(tokens[name]["$value"], name)
                fam_name = "type.family.heading" if key.startswith(("display", "h")) else "type.family.body"
                fam = serialize_css_value(tokens[fam_name]["$value"], fam_name)
                rows.append(
                    f'<div class="tr"><code>type.size.{key}</code>'
                    f'<span style="font-family:{fam};font-size:{size};line-height:1.25">Commissioning Report</span>'
                    f'<em>{size}</em></div>'
                )
        return "\n".join(rows)

    return f"""<!doctype html>
<html lang="id"><head><meta charset="utf-8"><title>Signal — pitch deck system</title>
<link rel="stylesheet" href="../css/tokens.css">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Manrope:wght@400;500;600;700;800&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:var(--ds-surface-base);color:var(--ds-text-primary);
  font-family:var(--ds-type-family-body);font-size:var(--ds-type-size-body);line-height:var(--ds-type-leading-relaxed);
  max-width:1000px;margin:0 auto;padding:var(--ds-space-11) var(--ds-space-8)}}
h1{{font-family:var(--ds-type-family-heading);font-size:var(--ds-type-size-h1);line-height:var(--ds-type-leading-tight);
  letter-spacing:var(--ds-type-tracking-tight);margin-bottom:var(--ds-space-3)}}
h2{{font-family:var(--ds-type-family-heading);font-size:var(--ds-type-size-h2);margin:var(--ds-space-10) 0 var(--ds-space-5);
  padding-top:var(--ds-space-5);border-top:1px solid var(--ds-border-subtle)}}
h3{{font-size:var(--ds-type-size-h4);margin:var(--ds-space-7) 0 var(--ds-space-3)}}
p.lead{{color:var(--ds-text-secondary);max-width:640px;margin-bottom:var(--ds-space-8)}}
.kicker{{font-family:var(--ds-type-family-mono);font-size:var(--ds-type-size-label);letter-spacing:var(--ds-type-tracking-caps);
  text-transform:uppercase;color:var(--ds-text-secondary);margin-bottom:var(--ds-space-4)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:var(--ds-space-3)}}
.chip{{border:1px solid var(--ds-border-subtle);border-radius:var(--ds-radius-md);padding:var(--ds-space-4);
  display:flex;flex-direction:column;gap:2px;font-family:var(--ds-type-family-mono);font-size:10.5px;min-height:74px;justify-content:flex-end}}
.tr{{display:flex;align-items:baseline;gap:var(--ds-space-5);padding:var(--ds-space-3) 0;border-bottom:1px solid var(--ds-border-subtle)}}
.tr code{{font-family:var(--ds-type-family-mono);font-size:11px;color:var(--ds-text-secondary);width:180px;flex:none}}
.tr em{{font-family:var(--ds-type-family-mono);font-size:11px;color:var(--ds-text-secondary);margin-left:auto;font-style:normal}}
.demo{{display:flex;gap:var(--ds-space-4);align-items:center;flex-wrap:wrap;margin:var(--ds-space-4) 0}}
.btn{{font-family:var(--ds-type-family-body);font-size:var(--ds-type-size-body-sm);font-weight:600;
  padding:var(--ds-space-4) var(--ds-space-6);border-radius:var(--ds-radius-md);border:1px solid transparent;cursor:pointer}}
.btn.p{{background:var(--ds-brand-primary);color:var(--ds-text-on-brand)}}
.btn.p:hover{{background:var(--ds-brand-hover)}}
.btn.s{{background:transparent;color:var(--ds-text-primary);border-color:var(--ds-border-default)}}
.card{{background:var(--ds-surface-raised);border:1px solid var(--ds-border-subtle);border-radius:var(--ds-radius-md);
  padding:var(--ds-space-7);box-shadow:var(--ds-shadow-sm);flex:1;min-width:240px}}
.card h4{{font-family:var(--ds-type-family-heading);font-size:var(--ds-type-size-h4);margin-bottom:var(--ds-space-2)}}
.card p{{font-size:var(--ds-type-size-body-sm);color:var(--ds-text-secondary);line-height:var(--ds-type-leading-normal)}}
.tag{{display:inline-block;font-family:var(--ds-type-family-mono);font-size:10px;letter-spacing:var(--ds-type-tracking-wide);
  text-transform:uppercase;padding:3px var(--ds-space-3);border-radius:var(--ds-radius-sm);
  background:var(--ds-brand-subtle);color:var(--ds-brand-primary);margin-top:var(--ds-space-4)}}
table{{width:100%;border-collapse:collapse;font-size:var(--ds-type-size-body-sm);margin-top:var(--ds-space-4)}}
th{{text-align:left;font-family:var(--ds-type-family-mono);font-size:10px;letter-spacing:var(--ds-type-tracking-wide);
  text-transform:uppercase;color:var(--ds-table-header-fg);padding:var(--ds-space-3) 0;border-bottom:1px solid var(--ds-table-row-border);font-weight:500}}
td{{padding:var(--ds-space-4) 0;border-bottom:1px solid var(--ds-table-row-border)}}
tbody tr:hover{{background:var(--ds-table-row-hover-bg)}}
.meta{{font-family:var(--ds-type-family-mono);font-size:11px;color:var(--ds-text-secondary);margin-top:var(--ds-space-11)}}
</style></head><body>
<div class="kicker">Signal · v0.14.0 · {label}</div>
<h1>Signal</h1>
<p class="lead">Gabungan dua bahasa: disiplin deck pitch (satu ide per slide, display besar) dan bahasa infografik (garis hairline, label small-caps, modul bernomor). Nilai mentah hanya hidup di lapis core.</p>

<h2>Surface &amp; text</h2>
<div class="grid">
{swatches(light, "surface")}
{swatches(light, "text")}
</div>

<h2>Brand</h2>
<div class="grid">
{swatches(light, "brand")}
</div>

<h2>Status</h2>
<div class="grid">
{swatches(light, "status")}
</div>

<h2>Type scale</h2>
{type_rows(light)}

<h2>Components</h2>
<div class="demo">
  <button class="btn p">Primary action</button>
  <button class="btn s">Secondary</button>
  <div class="card"><h4>Card title</h4><p>Surface, border, radius, dan shadow semuanya dari token — tidak ada nilai hardcoded.</p><span class="tag">status · active</span></div>
</div>

<h2>Data table</h2>
<table><thead><tr><th>Equipment</th><th>Status</th><th>Verified</th></tr></thead>
<tbody>
<tr><td>Chiller CH-01</td><td>Passed</td><td>24 Nov 2026</td></tr>
<tr><td>AHU-03</td><td>Pending</td><td>—</td></tr>
</tbody></table>

<p class="meta">Generated by build/build.py — jangan edit dist/ secara manual.</p>
</body></html>
"""
