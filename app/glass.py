"""Frosted glass finish shared by the island and the top bar's chips: a light
tint over the real background blur, a soft sheen from the top, and a rim that is
bright along the top edge and fades toward the bottom."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen

TINT = 0.46          # how much of the island colour covers the blur
OPEN_TINT = 0.78     # the opened island: it usually sits over busy windows full of text
FEATHER = 6          # px the edge cover fades into the blur
GAP_COVER = 0.92     # total cover where the blur doesn't reach (the very ends of rounded corners)


def frosted(cfg) -> bool:
    return bool(cfg.get("frosted", True)) and bool(cfg.get("island_blur", True))


def sheen(p: QPainter, path: QPainterPath, r: QRectF, strength: float = 1.0):
    g = QLinearGradient(0, r.top(), 0, r.bottom())
    g.setColorAt(0.0, QColor(255, 255, 255, round(32 * strength)))
    g.setColorAt(0.5, QColor(255, 255, 255, round(7 * strength)))
    g.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(path, g)


_gap_cache: dict = {}


def fill_gaps(p: QPainter, shape: QPainterPath, rects, dpr: float, color: QColor, base: float):
    """The blur is one window with small rounded corners, a little inside the shape.
    Tint the margin between them more (up to GAP_COVER in total over the `base`
    tint already painted), fading a few px into the blur in smooth rounded rings,
    so neither sharp background nor a hard inner edge shows.
    rects: the blur (x, y, w, h) in physical px relative to the widget."""
    rects = [r for r in rects if r[2] > 0 and r[3] > 0]
    if len(rects) != 1:
        return
    x, y, w, h = rects[0]
    inner = QRectF(x / dpr, y / dpr, w / dpr, h / dpr)
    b = shape.boundingRect()
    key = (rects[0], round(b.x(), 1), round(b.y(), 1), round(b.width(), 1), round(b.height(), 1),
           shape.elementCount(), dpr)
    rings = _gap_cache.get(key)
    if rings is None:
        from .winblur import DWM_RADIUS
        steps = max(1, min(FEATHER, int(min(inner.width(), inner.height()) / 4)))

        def rounded(i):
            path = QPainterPath()
            rad = max(0.0, DWM_RADIUS - i)
            path.addRoundedRect(inner.adjusted(i, i, -i, -i), rad, rad)
            return path

        rings = [shape.subtracted(rounded(0))]                     # the margin: full cover
        for i in range(steps):                                     # then fading rings inside
            rings.append(shape.intersected(rounded(i)).subtracted(rounded(i + 1)))
        if len(_gap_cache) > 48:          # animations make many sizes; keep it small
            _gap_cache.clear()
        _gap_cache[key] = rings
    extra = max(0.0, 1.0 - (1.0 - GAP_COVER) / max(0.01, 1.0 - base))
    n = len(rings) - 1
    for i, ring in enumerate(rings):
        if ring.isEmpty():
            continue
        c = QColor(color)
        c.setAlphaF(extra if i == 0 else extra * 0.6 * (1.0 - i / (n + 1)))
        p.fillPath(ring, c)


def rim_pen(r: QRectF, top: int = 92, bottom: int = 20) -> QPen:
    g = QLinearGradient(0, r.top(), 0, r.bottom())
    g.setColorAt(0.0, QColor(255, 255, 255, top))
    g.setColorAt(1.0, QColor(255, 255, 255, bottom))
    return QPen(QBrush(g), 1)
