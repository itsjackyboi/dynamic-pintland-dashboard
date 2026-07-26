# dynamic-pintland-dashboard

A 1:1 visual reproduction of **The High Chronicle** PowerPoint deck as a static
HTML website.

## Layout

| Path | Purpose |
|---|---|
| `index.html` | The site — both pages (The Daily Draught front page and The High Chronicle article page), rendered at the deck's native 1536×1024 canvas and scaled to fit the viewport |
| `assets/img/` | All artwork extracted from the deck |
| `assets/fonts/` | The deck's embedded fonts (Engravers' Old English BT, Cinzel, Cinzel Bold, EB Garamond, EB Garamond Semi-Bold, Calibri) extracted as TTF |
| `source/The_High_Chronicle.pptx` | The original deck |
| `tools/pptx_to_html.py` | Converter that regenerates `index.html` + `assets/` from the deck (`python3 tools/pptx_to_html.py`, requires `lxml`) |
| `legacy-dashboard.html` | The previous hand-built dashboard page, kept for reference |

## Editing

Every element in `index.html` is an absolutely-positioned `<div>`/`<svg>` tagged
with `data-name` (the shape's name in the deck), with inline styles for
position, size, fonts and colors — edit text or move blocks directly in the
HTML. Note that re-running the converter overwrites `index.html` and `assets/`.

## Hosting

The site is fully static and self-contained — serve the repository root from
any web server (GitHub Pages works as-is).
