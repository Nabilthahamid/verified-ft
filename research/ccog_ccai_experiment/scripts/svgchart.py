"""Tiny static SVG charts for the thesis figures (no third-party library). Light mode, white surface.
Colours: the validated default categorical slots 1-5 in fixed order (scripts check: no FAIL; contrast WARN, so every
mark carries a visible value or name label); grey for 'not judged'.
Every chart has a title, axis labels, a legend for 2+ series and direct value labels, so colour is never alone."""
from html import escape

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]     # validated slots 1-5, light, fixed order
GREY = "#9c9c9c"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
FONT = "font-family='Segoe UI, Helvetica, Arial, sans-serif'"


def _t(x, y, s, size=12, anchor="start", fill=INK, weight="normal", rotate=None):
    rot = f" transform='rotate({rotate} {x} {y})'" if rotate is not None else ""
    return (f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' text-anchor='{anchor}' fill='{fill}' "
            f"font-weight='{weight}'{rot} {FONT}>{escape(str(s))}</text>")


def _frame(w, h, title, subtitle=None):
    out = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' width='{w}' height='{h}' role='img' "
           f"aria-label='{escape(title, quote=True)}'>", f"<rect width='{w}' height='{h}' fill='#ffffff'/>",
           _t(16, 26, title, 15, weight="600")]
    if subtitle:
        out.append(_t(16, 44, subtitle, 11.5, fill=INK2))
    return out


def _legend(out, names, colors, x, y):
    for i, (n, c) in enumerate(zip(names, colors)):
        out.append(f"<rect x='{x}' y='{y + i * 18 - 9}' width='11' height='11' rx='2' fill='{c}'/>")
        out.append(_t(x + 16, y + i * 18, n, 11.5))


def grouped_bars(title, groups, series, values, ymax=1.0, fmt="{:.0%}", ylabel="", subtitle=None, w=760, h=380,
                 colors=None, notes=None):
    """values[s][g]: one bar per series per group."""
    colors = colors or SERIES
    left, right, top, bottom = 64, 170, 64, 70
    pw, ph = w - left - right, h - top - bottom
    out = _frame(w, h, title, subtitle)
    for k in range(6):
        v = ymax * k / 5
        y = top + ph - ph * k / 5
        out.append(f"<line x1='{left}' x2='{left + pw}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/>")
        out.append(_t(left - 6, y + 4, fmt.format(v), 10.5, "end", INK2))
    if ylabel:
        out.append(_t(16, top + ph / 2, ylabel, 11, "middle", INK2, rotate=-90))
    gw = pw / len(groups)
    bw = min(34, (gw - 16) / len(series))
    for gi, g in enumerate(groups):
        x0 = left + gi * gw + (gw - bw * len(series) - 2 * (len(series) - 1)) / 2
        for si in range(len(series)):
            v = values[si][gi]
            if v is None:
                continue
            bh = ph * min(v, ymax) / ymax
            x = x0 + si * (bw + 2)
            y = top + ph - bh
            out.append(f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{max(bh, 0.5):.1f}' rx='3' fill='{colors[si]}'/>")
            out.append(_t(x + bw / 2, y - 4, fmt.format(v), 9.5, "middle"))
        for li, line in enumerate(str(g).split("\n")):
            out.append(_t(left + gi * gw + gw / 2, top + ph + 16 + li * 13, line, 10.5, "middle"))
    out.append(f"<line x1='{left}' x2='{left + pw}' y1='{top + ph}' y2='{top + ph}' stroke='{INK2}'/>")
    if len(series) > 1:
        _legend(out, series, colors, left + pw + 18, top + 10)
    for i, n in enumerate(notes or []):
        out.append(_t(16, h - 12 - 14 * (len(notes) - 1 - i), n, 10.5, fill=INK2))
    return "\n".join(out + ["</svg>"])


def stacked_bars(title, groups, parts, values, colors, subtitle=None, w=900, h=420, notes=None, xlabel="items"):
    """Horizontal stacked bars: values[g][p] counts. Each segment labelled with its count when wide enough."""
    left, right, top, bottom = 230, 170, 60, 50 + 14 * len(notes or [])
    pw = w - left - right
    ph = h - top - bottom
    bh = min(24, ph / len(groups) - 6)
    total = max(sum(v) for v in values) or 1
    out = _frame(w, h, title, subtitle)
    for gi, g in enumerate(groups):
        y = top + gi * (ph / len(groups)) + 4
        out.append(_t(left - 8, y + bh / 2 + 4, g, 11, "end"))
        x = left
        for pi, v in enumerate(values[gi]):
            if v <= 0:
                continue
            sw = pw * v / total
            out.append(f"<rect x='{x:.1f}' y='{y:.1f}' width='{max(sw - 2, 0.5):.1f}' height='{bh:.1f}' rx='2' fill='{colors[pi]}'/>")
            if sw > 18:
                out.append(_t(x + (sw - 2) / 2, y + bh / 2 + 4, v, 10, "middle", "#ffffff", "600"))
            x += sw
    out.append(_t(left + pw / 2, top + ph + 22, xlabel, 11, "middle", INK2))
    _legend(out, parts, colors, left + pw + 18, top + 10)
    for i, n in enumerate(notes or []):
        out.append(_t(16, h - 12 - 14 * (len(notes) - 1 - i), n, 10.5, fill=INK2))
    return "\n".join(out + ["</svg>"])


def lines(title, series, curves, xlabel="", ylabel="", subtitle=None, w=760, h=380, colors=None):
    """curves[s] = [y0, y1, ...] over steps 1..n, with a legend (end labels of near-equal curves would collide)."""
    colors = colors or SERIES
    left, right, top, bottom = 64, 120, 64, 54
    pw, ph = w - left - right, h - top - bottom
    n = max(len(c) for c in curves)
    ymax = max(max(c) for c in curves) * 1.05
    out = _frame(w, h, title, subtitle)
    for k in range(6):
        y = top + ph - ph * k / 5
        out.append(f"<line x1='{left}' x2='{left + pw}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/>")
        out.append(_t(left - 6, y + 4, f"{ymax * k / 5:.2f}", 10.5, "end", INK2))
    for si, c in enumerate(curves):
        pts = " ".join(f"{left + pw * i / max(n - 1, 1):.1f},{top + ph - ph * v / ymax:.1f}" for i, v in enumerate(c))
        out.append(f"<polyline points='{pts}' fill='none' stroke='{colors[si]}' stroke-width='2'/>")
    if len(series) > 1:
        _legend(out, series, colors, left + pw + 18, top + 10)
    out.append(_t(left + pw / 2, h - 16, xlabel, 11, "middle", INK2))
    out.append(_t(16, top + ph / 2, ylabel, 11, "middle", INK2, rotate=-90))
    for k in (0, 0.5, 1):
        out.append(_t(left + pw * k, top + ph + 16, round(1 + (n - 1) * k), 10.5, "middle", INK2))
    return "\n".join(out + ["</svg>"])


def hbars(title, labels, values, colors, legend=None, fmt="{:.3f}", subtitle=None, w=900, xmax=None, notes=None):
    """Horizontal bars, one per label, each with its own colour (from a legend of categories) and a value label."""
    left, right, top = 380, 230, 60
    row = 22
    h = top + row * len(labels) + 50 + 14 * len(notes or [])
    pw = w - left - right
    xmax = xmax or max(values) or 1
    out = _frame(w, h, title, subtitle)
    for i, (lab, v, c) in enumerate(zip(labels, values, colors)):
        y = top + i * row
        out.append(_t(left - 8, y + 14, lab if len(lab) <= 58 else lab[:56] + "…", 10.5, "end"))
        bw = pw * v / xmax
        out.append(f"<rect x='{left}' y='{y + 3}' width='{max(bw, 0.5):.1f}' height='{row - 6}' rx='3' fill='{c}'/>")
        out.append(_t(left + bw + 5, y + 15, fmt.format(v), 10))
    if legend:
        _legend(out, [n for n, _ in legend], [c for _, c in legend], left + pw + 40, top + 10)
    for i, n in enumerate(notes or []):
        out.append(_t(16, h - 12 - 14 * (len(notes) - 1 - i), n, 10.5, fill=INK2))
    return "\n".join(out + ["</svg>"])


def grid(title, rows, cols, cells, colors, subtitle=None, w=980, notes=None, first=360):
    """A table of labelled coloured cells: cells[r][c] = text; colors maps text -> fill (white text on it)."""
    top, row = 60, 30
    cw = (w - first - 20) / len(cols)
    h = top + 26 + row * len(rows) + 30 + 14 * len(notes or [])
    out = _frame(w, h, title, subtitle)
    for j, c in enumerate(cols):
        out.append(_t(first + j * cw + cw / 2, top + 14, c, 11, "middle", INK2, "600"))
    for i, r in enumerate(rows):
        y = top + 26 + i * row
        out.append(_t(first - 10, y + 19, r if len(r) <= 56 else r[:54] + "…", 10.5, "end"))
        for j in range(len(cols)):
            v = cells[i][j]
            fill = colors.get(v.split()[0] if v else "", GREY)
            out.append(f"<rect x='{first + j * cw + 3:.1f}' y='{y + 3}' width='{cw - 6:.1f}' height='{row - 6}' rx='4' fill='{fill}'/>")
            out.append(_t(first + j * cw + cw / 2, y + 19, v, 10.5, "middle", "#ffffff" if fill != "#ffffff" else INK, "600"))
    for i, n in enumerate(notes or []):
        out.append(_t(16, h - 12 - 14 * (len(notes) - 1 - i), n, 10.5, fill=INK2))
    return "\n".join(out + ["</svg>"])


def flow(title, boxes, subtitle=None, w=980, h=None, notes=None, cols=None):
    """Boxes left to right (wrapping into rows of `cols`), joined by arrows. boxes = [(heading, [lines])]."""
    import textwrap
    cols = cols or len(boxes)
    bw, gap = (w - 40 - (cols - 1) * 34) / cols, 34
    width = max(12, int((bw - 20) / 6.0))                    # characters that fit at 10.5 px
    boxes = [(head, [part for line in body for part in (textwrap.wrap(line, width) or [""])]) for head, body in boxes]
    lines = max(len(b[1]) for b in boxes)
    bh = 40 + 15 * lines
    nrows = (len(boxes) + cols - 1) // cols
    h = h or 70 + nrows * (bh + 40) + 14 * len(notes or [])
    out = _frame(w, h, title, subtitle)
    out.append("<defs><marker id='a' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
               f"<path d='M0,0 L10,5 L0,10 z' fill='{INK2}'/></marker></defs>")
    pos = []
    for k, (head, body) in enumerate(boxes):
        r, c = divmod(k, cols)
        if r % 2:
            c = cols - 1 - c                                   # snake so the arrows stay short
        x, y = 20 + c * (bw + gap), 64 + r * (bh + 40)
        pos.append((x, y))
        out.append(f"<rect x='{x:.1f}' y='{y}' width='{bw:.1f}' height='{bh}' rx='8' fill='#f4f7fb' stroke='{SERIES[0]}' stroke-width='1.5'/>")
        out.append(_t(x + 10, y + 20, head, 12, weight="600"))
        for i, line in enumerate(body):
            out.append(_t(x + 10, y + 38 + 15 * i, line, 10.5, fill=INK2))
    for k in range(len(boxes) - 1):
        (x1, y1), (x2, y2) = pos[k], pos[k + 1]
        if abs(y1 - y2) < 1:
            a, b = (x1 + bw, x2) if x2 > x1 else (x1, x2 + bw)
            out.append(f"<line x1='{a:.1f}' y1='{y1 + bh / 2}' x2='{b:.1f}' y2='{y2 + bh / 2}' stroke='{INK2}' stroke-width='1.5' marker-end='url(#a)'/>")
        else:
            out.append(f"<line x1='{x1 + bw / 2:.1f}' y1='{y1 + bh}' x2='{x2 + bw / 2:.1f}' y2='{y2}' stroke='{INK2}' stroke-width='1.5' marker-end='url(#a)'/>")
    for i, n in enumerate(notes or []):
        out.append(_t(16, h - 12 - 14 * (len(notes) - 1 - i), n, 10.5, fill=INK2))
    return "\n".join(out + ["</svg>"])
