"""
resume_pdf.py — Turn resume text (simple markdown-like format) into a clean one-column PDF.

Format understood:
    # Full Name
    contact line
    ## SECTION
    ### Job Title — Company | Dates
    - bullet
    plain text line

Rendering uses the Chromium that patchright already installed (headless, separate
from the LinkedIn browser profile), so no extra PDF library is needed.
"""

import html
import re

_CSS = """
@page { size: A4; margin: 14mm 15mm; }
* { box-sizing: border-box; }
body { font-family: "Inter", "Segoe UI", "Helvetica Neue", Arial, sans-serif; font-size: 10.3pt;
       line-height: 1.38; color: #1a1a1a; margin: 0; }
h1 { font-size: 20pt; margin: 0 0 2pt; letter-spacing: 0.2pt; }
.contact { color: #444; font-size: 9.5pt; margin-bottom: 8pt; }
h2 { font-size: 10.5pt; text-transform: uppercase; letter-spacing: 1pt; color: #1f3a8a;
     border-bottom: 1px solid #c7cfe3; padding-bottom: 2pt; margin: 11pt 0 5pt; }
h3 { font-size: 10.3pt; margin: 7pt 0 2pt; }
p { margin: 0 0 3pt; }
ul { margin: 1pt 0 4pt; padding-left: 14pt; }
li { margin-bottom: 2pt; }
.placeholder { background: #fff3c4; }
"""


def _inline(text: str) -> str:
    out = html.escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(\[add [^\]]+\])", r'<span class="placeholder">\1</span>', out)
    return out


def _auto_markup(text: str) -> str:
    """Plain text pulled from a PDF has no '#' markers: first line = name, ALL-CAPS lines = sections."""
    out, first = [], True
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            out.append("")
        elif first:
            out.append(f"# {line}")
            first = False
        elif len(line) <= 40 and line.upper() == line and re.search(r"[A-Z]", line):
            out.append(f"## {line}")
        elif line[:1] in "•▪●◦":
            out.append(f"- {line[1:].strip()}")
        else:
            out.append(line)
    return "\n".join(out)


def resume_text_to_html(text: str) -> str:
    if not any(l.lstrip().startswith("#") for l in text.splitlines()):
        text = _auto_markup(text)
    parts, bullets = [], []
    seen_name = False
    contact_done = False

    def flush():
        if bullets:
            parts.append("<ul>" + "".join(f"<li>{b}</li>" for b in bullets) + "</ul>")
            bullets.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("### "):
            flush(); parts.append(f"<h3>{_inline(line[4:])}</h3>")
        elif line.startswith("## "):
            flush(); parts.append(f"<h2>{_inline(line[3:])}</h2>"); contact_done = True
        elif line.startswith("# ") and not seen_name:
            flush(); parts.append(f"<h1>{_inline(line[2:])}</h1>"); seen_name = True
        elif line[:2] in ("- ", "* ", "• "):
            bullets.append(_inline(line[2:].strip()))
        elif seen_name and not contact_done:
            flush(); parts.append(f'<div class="contact">{_inline(line)}</div>'); contact_done = True
        else:
            flush(); parts.append(f"<p>{_inline(line)}</p>")
    flush()
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{_CSS}</style></head><body>{''.join(parts)}</body></html>"


async def render_resume_pdf(text: str) -> bytes:
    from patchright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(resume_text_to_html(text), wait_until="load")
            return await page.pdf(format="A4", print_background=True)
        finally:
            await browser.close()
