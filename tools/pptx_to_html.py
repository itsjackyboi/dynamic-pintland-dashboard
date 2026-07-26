#!/usr/bin/env python3
"""Convert source/The_High_Chronicle.pptx into a pixel-faithful static site.

Run from the repository root:  python3 tools/pptx_to_html.py
Requires: lxml.  Regenerates index.html plus everything under assets/, so any
hand edits made to those files are overwritten.
"""
import os, re, shutil, struct, html, tempfile, zipfile
from lxml import etree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECK = os.path.join(ROOT, 'source', 'The_High_Chronicle.pptx')
SRC = os.path.join(tempfile.gettempdir(), 'high-chronicle-unpacked')
OUT = ROOT
ASSETS = os.path.join(OUT, 'assets')

NS = {
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
}
def q(t):
    pre, local = t.split(':')
    return '{%s}%s' % (NS[pre], local)

EMU_PX = 9525.0          # 1 css px  == 9525 EMU (96 dpi)
PT_PX = 96.0 / 72.0      # 1 pt      == 1.3333 px


def n(v, d=0):
    return float(v) if v is not None else d


def fmt(v):
    s = ('%.3f' % v).rstrip('0').rstrip('.')
    return s if s not in ('', '-0') else '0'


# ---------------------------------------------------------------- fonts ----
def extract_fonts():
    """Pull the EOT-wrapped TrueType faces embedded in the deck."""
    pres = etree.parse(os.path.join(SRC, 'ppt/presentation.xml')).getroot()
    rels = {r.get('Id'): r.get('Target') for r in
            etree.parse(os.path.join(SRC, 'ppt/_rels/presentation.xml.rels')).getroot()}
    fonts = []
    outdir = os.path.join(ASSETS, 'fonts')
    os.makedirs(outdir, exist_ok=True)
    for ef in pres.iter(q('p:embeddedFont')):
        face = ef.find(q('p:font')).get('typeface')
        reg = ef.find(q('p:regular'))
        if reg is None:
            continue
        target = rels[reg.get(q('r:id'))]
        data = open(os.path.join(SRC, 'ppt', target), 'rb').read()
        font_data_size = struct.unpack('<I', data[4:8])[0]
        ttf = data[-font_data_size:]
        assert ttf[:4] in (b'\x00\x01\x00\x00', b'OTTO', b'true'), face
        slug = re.sub(r'[^A-Za-z0-9]+', '-', face).strip('-')
        fname = slug + '.ttf'
        open(os.path.join(outdir, fname), 'wb').write(ttf)
        fonts.append((face, fname))
    return fonts


# --------------------------------------------------------------- images ----
def copy_media():
    src = os.path.join(SRC, 'ppt/media')
    dst = os.path.join(ASSETS, 'img')
    os.makedirs(dst, exist_ok=True)
    for f in sorted(os.listdir(src)):
        shutil.copy2(os.path.join(src, f), os.path.join(dst, f))


# ------------------------------------------------------------ geometry -----
def get_xfrm(el):
    if el is None:
        return None
    x = el.find(q('a:xfrm'))
    if x is None:
        return None
    off, ext = x.find(q('a:off')), x.find(q('a:ext'))
    d = dict(x=int(off.get('x')), y=int(off.get('y')),
             cx=int(ext.get('cx')), cy=int(ext.get('cy')))
    co, ce = x.find(q('a:chOff')), x.find(q('a:chExt'))
    if co is not None and ce is not None:
        d.update(chx=int(co.get('x')), chy=int(co.get('y')),
                 chcx=int(ce.get('cx')), chcy=int(ce.get('cy')))
    return d


def flatten(node, tx, ty, sx, sy, acc):
    """Resolve nested group transforms into absolute EMU rects."""
    for ch in node:
        if ch.tag == q('p:grpSp'):
            g = get_xfrm(ch.find(q('p:grpSpPr')))
            if not g or not g.get('chcx') or not g.get('chcy'):
                flatten(ch, tx, ty, sx, sy, acc)
                continue
            nsx = sx * g['cx'] / g['chcx']
            nsy = sy * g['cy'] / g['chcy']
            flatten(ch,
                    tx + g['x'] * sx - g['chx'] * nsx,
                    ty + g['y'] * sy - g['chy'] * nsy,
                    nsx, nsy, acc)
        elif ch.tag == q('p:sp'):
            s = get_xfrm(ch.find(q('p:spPr')))
            if s is None:
                continue
            acc.append((ch,
                        (tx + s['x'] * sx) / EMU_PX,
                        (ty + s['y'] * sy) / EMU_PX,
                        s['cx'] * sx / EMU_PX,
                        s['cy'] * sy / EMU_PX))


def path_to_svg(path_el, w_px, h_px):
    """Emit an SVG `d` in css-pixel space plus a rect-ness verdict."""
    pw = float(path_el.get('w') or 0) or 1
    ph = float(path_el.get('h') or 0) or 1
    kx, ky = w_px / pw, h_px / ph
    d, xs, ys, curved = [], [], [], False
    for seg in path_el:
        tag = etree.QName(seg).localname
        pts = [(float(p.get('x')) * kx, float(p.get('y')) * ky)
               for p in seg.findall(q('a:pt'))]
        for px, py in pts:
            xs.append(px); ys.append(py)
        if tag == 'moveTo':
            d.append('M%s %s' % (fmt(pts[0][0]), fmt(pts[0][1])))
        elif tag == 'lnTo':
            d.append('L%s %s' % (fmt(pts[0][0]), fmt(pts[0][1])))
        elif tag == 'cubicBezTo':
            curved = True
            d.append('C' + ' '.join('%s %s' % (fmt(a), fmt(b)) for a, b in pts))
        elif tag == 'quadBezTo':
            curved = True
            d.append('Q' + ' '.join('%s %s' % (fmt(a), fmt(b)) for a, b in pts))
        elif tag == 'close':
            d.append('Z')
    # An axis-aligned rectangle covering the whole box can be a plain <div>.
    is_rect = (not curved
               and all(abs(v) < .05 or abs(v - w_px) < .05 for v in xs)
               and all(abs(v) < .05 or abs(v - h_px) < .05 for v in ys)
               and len(set(round(v) for v in xs)) == 2
               and len(set(round(v) for v in ys)) == 2)
    return ' '.join(d), is_rect


# ---------------------------------------------------------------- fills ----
def srgb(el):
    """<a:srgbClr> -> css color, honouring a nested <a:alpha>."""
    hexv = el.get('val')
    alpha = el.find(q('a:alpha'))
    if alpha is None:
        return '#' + hexv
    a = int(alpha.get('val')) / 100000.0
    r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    return 'rgba(%d,%d,%d,%s)' % (r, g, b, fmt(a))


def grad_stops(gf):
    stops = []
    for gs in gf.find(q('a:gsLst')):
        stops.append((int(gs.get('pos')) / 1000.0, srgb(gs.find(q('a:srgbClr')))))
    stops.sort()
    ang = 0
    lin = gf.find(q('a:lin'))
    if lin is not None:
        ang = int(lin.get('ang') or 0) / 60000.0
    return stops, ang


def grad_css(gf):
    stops, ang = grad_stops(gf)
    # DrawingML 0deg points right; css 0deg points up.
    css_ang = (ang + 90) % 360
    return 'linear-gradient(%sdeg,%s)' % (
        fmt(css_ang), ','.join('%s %s%%' % (c, fmt(p)) for p, c in stops))


def blip_rect(bf, w, h):
    """Resolve <a:stretch><a:fillRect> insets into a css background box."""
    fr = bf.find(q('a:stretch'))
    fr = fr.find(q('a:fillRect')) if fr is not None else None
    l = t = r = b = 0.0
    if fr is not None:
        l = n(fr.get('l')) / 100000.0
        t = n(fr.get('t')) / 100000.0
        r = n(fr.get('r')) / 100000.0
        b = n(fr.get('b')) / 100000.0
    x0, y0 = l * w, t * h
    return x0, y0, w - r * w - x0, h - b * h - y0


def shape_paint(sp_pr, rels, w, h):
    """Return (css background props, svg paint dict) for a shape's fill."""
    bf = sp_pr.find(q('a:blipFill'))
    if bf is not None:
        blip = bf.find(q('a:blip'))
        amf = blip.find(q('a:alphaModFix'))
        opacity = 1.0 if amf is None else int(amf.get('amt')) / 100000.0
        target = rels[blip.get(q('r:embed'))]
        url = 'assets/img/' + os.path.basename(target)
        x0, y0, bw, bh = blip_rect(bf, w, h)
        return dict(kind='image', url=url, rect=(x0, y0, bw, bh), opacity=opacity)
    sf = sp_pr.find(q('a:solidFill'))
    if sf is not None:
        return dict(kind='solid', color=srgb(sf.find(q('a:srgbClr'))))
    gf = sp_pr.find(q('a:gradFill'))
    if gf is not None:
        return dict(kind='grad', css=grad_css(gf), el=gf)
    return dict(kind='none')


def shape_stroke(sp_pr):
    ln = sp_pr.find(q('a:ln'))
    if ln is None:
        return None
    sf = ln.find(q('a:solidFill'))
    if sf is None:
        return None
    return dict(w=n(ln.get('w'), 9525) / EMU_PX,
                color=srgb(sf.find(q('a:srgbClr'))),
                cap=ln.get('cap') or 'flat')


# ----------------------------------------------------------------- text ----
ALIGN = {'l': 'left', 'ctr': 'center', 'r': 'right', 'just': 'justify'}
ANCHOR = {'t': 'flex-start', 'ctr': 'center', 'b': 'flex-end'}


def css_font_name(face):
    """Quote-free css family name: these end up inside style="..." attributes,
    so anything needing quotes would terminate the attribute early."""
    return re.sub(r'\s+', ' ', re.sub(r"[^A-Za-z0-9 ]+", ' ', face)).strip()


def font_family(face):
    fallback = 'sans-serif' if 'calibri' in (face or '').lower() else 'serif'
    return '%s,%s' % (css_font_name(face), fallback)


def run_style(rpr):
    st = []
    sz = rpr.get('sz')
    if sz:
        st.append('font-size:%spx' % fmt(int(sz) / 100.0 * PT_PX))
    latin = rpr.find(q('a:latin'))
    face = latin.get('typeface') if latin is not None else None
    if face:
        st.append('font-family:%s' % font_family(face))
    # The deck embeds real bold/semibold faces; don't ask the browser to
    # synthesise a second layer of weight on top of them.
    if rpr.get('b') == 'true' and not re.search(r'(bold)$', face or '', re.I):
        st.append('font-weight:700')
    else:
        st.append('font-weight:400')
    spc = rpr.get('spc')
    if spc and int(spc):
        st.append('letter-spacing:%spx' % fmt(int(spc) / 100.0 * PT_PX))
    sf = rpr.find(q('a:solidFill'))
    if sf is not None:
        st.append('color:%s' % srgb(sf.find(q('a:srgbClr'))))
    return ';'.join(st)


def text_html(tx_body, indent, box_h):
    body = tx_body.find(q('a:bodyPr'))
    anchor = ANCHOR.get(body.get('anchor', 't'), 'flex-start')
    paras = []
    all_p = tx_body.findall(q('a:p'))
    line_h = 0.0
    for p in all_p:
        ppr = p.find(q('a:pPr'))
        ls = ppr.find(q('a:lnSpc')) if ppr is not None else None
        pts = ls.find(q('a:spcPts')) if ls is not None else None
        if pts is not None:
            line_h = max(line_h, int(pts.get('val')) / 100.0 * PT_PX)
    # Canva sized every box to its own layout. If the box only has room for as
    # many lines as there are paragraphs, the source never wrapped this text,
    # so neither should we — browser metrics differ by a pixel or two and a
    # spurious wrap would push the block into whatever sits below it.
    nowrap = bool(line_h) and round(box_h / line_h) <= len(all_p)

    for p in all_p:
        ppr = p.find(q('a:pPr'))
        st = []
        if ppr is not None:
            st.append('text-align:%s' % ALIGN.get(ppr.get('algn', 'l'), 'left'))
            ls = ppr.find(q('a:lnSpc'))
            if ls is not None and ls.find(q('a:spcPts')) is not None:
                v = int(ls.find(q('a:spcPts')).get('val')) / 100.0 * PT_PX
                st.append('line-height:%spx' % fmt(v))
            elif ls is not None and ls.find(q('a:spcPct')) is not None:
                st.append('line-height:%s%%' % fmt(int(ls.find(q('a:spcPct')).get('val')) / 1000.0))
        runs = []
        for r in p.findall(q('a:r')):
            t = r.find(q('a:t')).text or ''
            runs.append('<span style="%s">%s</span>'
                        % (run_style(r.find(q('a:rPr'))), html.escape(t)))
        if not runs:
            runs.append('<span>&#8203;</span>')
        if nowrap:
            st.append('white-space:pre')
        paras.append('%s<p style="%s">%s</p>' % (indent, ';'.join(st), ''.join(runs)))
    return anchor, '\n'.join(paras)


# ------------------------------------------------------------ rendering ----
def render_shape(sp, X, Y, W, H, rels, idx):
    sp_pr = sp.find(q('p:spPr'))
    nv = sp.find(q('p:nvSpPr')).find(q('p:cNvPr'))
    name = nv.get('name') or ''
    descr = nv.get('descr') or ''
    tx_body = sp.find(q('p:txBody'))
    paint = shape_paint(sp_pr, rels, W, H)
    stroke = shape_stroke(sp_pr)

    if paint['kind'] == 'image' and paint['opacity'] == 0:
        paint = dict(kind='none')          # Canva's invisible text-slot backing

    cust = sp_pr.find(q('a:custGeom'))
    d, is_rect = '', True
    if cust is not None:
        path = cust.find(q('a:pathLst')).find(q('a:path'))
        d, is_rect = path_to_svg(path, W, H)

    out = []
    attrs = ' data-name="%s"' % html.escape(name)
    if descr:
        attrs += ' data-src="%s"' % html.escape(descr)

    if paint['kind'] == 'none' and stroke is None and tx_body is None:
        return []                           # nothing would be painted

    # -- non-rectangular outline: fall back to SVG ---------------------------
    if not is_rect and d:
        pad = (stroke['w'] / 2 + 1) if stroke else 0
        vb = '%s %s %s %s' % (fmt(-pad), fmt(-pad), fmt(W + 2 * pad), fmt(H + 2 * pad))
        fill, defs = 'none', []
        if paint['kind'] == 'solid':
            fill = paint['color']
        elif paint['kind'] == 'grad':
            gid = 'g%d' % idx
            stops, ang = grad_stops(paint['el'])
            rad = ang * 3.141592653589793 / 180.0
            import math
            x1, y1 = .5 - math.cos(rad) / 2, .5 - math.sin(rad) / 2
            x2, y2 = .5 + math.cos(rad) / 2, .5 + math.sin(rad) / 2
            defs.append('<linearGradient id="%s" x1="%s" y1="%s" x2="%s" y2="%s">%s</linearGradient>'
                        % (gid, fmt(x1), fmt(y1), fmt(x2), fmt(y2),
                           ''.join('<stop offset="%s%%" stop-color="%s"/>' % (fmt(p), c)
                                   for p, c in stops)))
            fill = 'url(#%s)' % gid
        elif paint['kind'] == 'image':
            cid = 'c%d' % idx
            x0, y0, bw, bh = paint['rect']
            defs.append('<clipPath id="%s"><path d="%s"/></clipPath>' % (cid, d))
            out.append(
                '<svg class="sh"%s style="left:%spx;top:%spx;width:%spx;height:%spx" '
                'viewBox="%s" preserveAspectRatio="none"><defs>%s</defs>'
                '<image href="%s" x="%s" y="%s" width="%s" height="%s" '
                'preserveAspectRatio="none" clip-path="url(#%s)"/>%s</svg>'
                % (attrs, fmt(X), fmt(Y), fmt(W), fmt(H), vb, ''.join(defs),
                   paint['url'], fmt(x0), fmt(y0), fmt(bw), fmt(bh), cid,
                   ('<path d="%s" fill="none" stroke="%s" stroke-width="%s" '
                    'stroke-linejoin="miter" stroke-linecap="%s"/>'
                    % (d, stroke['color'], fmt(stroke['w']),
                       'square' if stroke['cap'] == 'sq' else 'butt')) if stroke else ''))
            return out
        st = ''
        if stroke:
            st = (' stroke="%s" stroke-width="%s" stroke-linejoin="miter" stroke-linecap="%s"'
                  % (stroke['color'], fmt(stroke['w']),
                     'square' if stroke['cap'] == 'sq' else 'butt'))
        out.append(
            '<svg class="sh"%s style="left:%spx;top:%spx;width:%spx;height:%spx" '
            'viewBox="%s" preserveAspectRatio="none">%s<path d="%s" fill="%s"%s/></svg>'
            % (attrs, fmt(X), fmt(Y), fmt(W), fmt(H), vb,
               ('<defs>%s</defs>' % ''.join(defs)) if defs else '', d, fill, st))
        return out

    # -- rectangle: plain div ------------------------------------------------
    css = ['left:%spx' % fmt(X), 'top:%spx' % fmt(Y),
           'width:%spx' % fmt(W), 'height:%spx' % fmt(H)]
    if stroke:
        # DrawingML centres the stroke on the outline; css draws it inside.
        hw = stroke['w'] / 2
        css[0] = 'left:%spx' % fmt(X - hw)
        css[1] = 'top:%spx' % fmt(Y - hw)
        css[2] = 'width:%spx' % fmt(W + stroke['w'])
        css[3] = 'height:%spx' % fmt(H + stroke['w'])
        css.append('border:%spx solid %s' % (fmt(stroke['w']), stroke['color']))
        css.append('box-sizing:border-box')
    if paint['kind'] == 'solid':
        css.append('background:%s' % paint['color'])
    elif paint['kind'] == 'grad':
        css.append('background:%s' % paint['css'])
    elif paint['kind'] == 'image':
        x0, y0, bw, bh = paint['rect']
        css.append('background-image:url(%s)' % paint['url'])
        css.append('background-repeat:no-repeat')
        css.append('background-size:%spx %spx' % (fmt(bw), fmt(bh)))
        css.append('background-position:%spx %spx' % (fmt(x0), fmt(y0)))
        if paint['opacity'] < 1:
            css.append('opacity:%s' % fmt(paint['opacity']))
    if tx_body is None:
        out.append('<div class="sh"%s style="%s"></div>' % (attrs, ';'.join(css)))
        return out

    anchor, inner = text_html(tx_body, '      ', H)
    css.append('justify-content:%s' % anchor)
    out.append('<div class="tx"%s style="%s">\n%s\n    </div>'
               % (attrs, ';'.join(css), inner))
    return out


def render_slide(num):
    root = etree.parse(os.path.join(SRC, 'ppt/slides/slide%d.xml' % num)).getroot()
    rels = {r.get('Id'): r.get('Target') for r in
            etree.parse(os.path.join(SRC, 'ppt/slides/_rels/slide%d.xml.rels' % num)).getroot()}
    tree = root.find(q('p:cSld')).find(q('p:spTree'))
    acc = []
    flatten(tree, 0, 0, 1.0, 1.0, acc)
    parts = []
    for i, (sp, X, Y, W, H) in enumerate(acc):
        parts += ['    ' + s for s in render_shape(sp, X, Y, W, H, rels, i + num * 1000)]
    return '\n'.join(parts)


# ------------------------------------------------------------------ main ---
def main():
    if os.path.isdir(SRC):
        shutil.rmtree(SRC)
    zipfile.ZipFile(DECK).extractall(SRC)
    os.makedirs(ASSETS, exist_ok=True)
    fonts = extract_fonts()
    copy_media()

    pres = etree.parse(os.path.join(SRC, 'ppt/presentation.xml')).getroot()
    sz = pres.find(q('p:sldSz'))
    W = int(sz.get('cx')) / EMU_PX
    H = int(sz.get('cy')) / EMU_PX

    face_css = '\n'.join(
        '@font-face{font-family:%s;src:url("assets/fonts/%s") format("truetype");'
        'font-weight:normal;font-style:normal;font-display:block}'
        % (css_font_name(face), fn)
        for face, fn in fonts)

    css = """*{margin:0;padding:0;box-sizing:content-box}
html,body{background:#1b1610}
body{display:flex;flex-direction:column;align-items:center;gap:24px;padding:24px 0}

/* Every page is laid out at the deck's native 1536 x 1024 and then scaled
   uniformly to the viewport, so proportions never change. */
.page{width:%(W)spx;height:%(H)spx;transform-origin:top center;flex:none}
.slide{position:relative;width:%(W)spx;height:%(H)spx;overflow:hidden;background:#fff}

.sh{position:absolute;display:block}
.tx{position:absolute;display:flex;flex-direction:column;align-items:stretch}
.tx>p{width:100%%;white-space:pre-wrap;margin:0}
""" % dict(W=fmt(W), H=fmt(H))

    script = """<script>
(function () {
  var pages = document.querySelectorAll('.page');
  function fit() {
    var s = Math.min(1, (window.innerWidth - 24) / %(W)s);
    for (var i = 0; i < pages.length; i++) {
      pages[i].style.transform = 'scale(' + s + ')';
      pages[i].style.height = (%(H)s * s) + 'px';
    }
  }
  fit();
  window.addEventListener('resize', fit);
})();
</script>""" % dict(W=fmt(W), H=fmt(H))

    slides = []
    for num, title in ((1, 'The Daily Draught'), (2, 'The High Chronicle')):
        slides.append('  <!-- %s -->\n  <div class="page"><div class="slide" id="slide-%d">\n%s\n  </div></div>'
                      % (title, num, render_slide(num)))

    doc = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>The High Chronicle</title>
<style>
%s

%s</style>
</head>
<body>
%s
%s
</body>
</html>
""" % (face_css, css, '\n\n'.join(slides), script)

    open(os.path.join(OUT, 'index.html'), 'w').write(doc)
    print('wrote index.html  %.1f KB' % (len(doc) / 1024.0))


if __name__ == '__main__':
    main()
