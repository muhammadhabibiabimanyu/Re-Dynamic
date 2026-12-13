"""Frosted glass finish shared by the island and the top bar's chips: a light
tint over the real background blur, a soft sheen from the top, and a rim that is
bright along the top edge and fades toward the bottom."""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen

TINT = 0.46          # how much of the island colour covers the blur
OPEN_TINT = 0.78     # the opened island: it usually sits over busy windows full of text
GAP_COVER = 0.96     # total cover where the blur doesn't reach (the very ends of rounded corners)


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
    """The blur is made of rectangles stepping in along rounded corners, so thin
    slivers at the corners get none. Tint those more (up to GAP_COVER in total,
    over the `base` tint already painted) so nothing sharp shows through them.
    rects: (x, y, w, h) in physical px relative to the widget."""
    b = shape.boundingRect()
    key = (tuple(rects), round(b.x(), 1), round(b.y(), 1), round(b.width(), 1), round(b.height(), 1),
           shape.elementCount(), dpr)
    gaps = _gap_cache.get(key)
    if gaps is None:
        union = QPainterPath()
        for x, y, w, h in rects:
            if w > 0 and h > 0:
                union.addRect(QRectF(x / dpr, y / dpr, w / dpr, h / dpr))
        gaps = shape.subtracted(union)
        if len(_gap_cache) > 48:          # animations make many sizes; keep it small
            _gap_cache.clear()
        _gap_cache[key] = gaps
    if gaps.isEmpty():
        return
    extra = max(0.0, 1.0 - (1.0 - GAP_COVER) / max(0.01, 1.0 - base))
    c = QColor(color)
    c.setAlphaF(extra)
    p.fillPath(gaps, c)


def rim_pen(r: QRectF, top: int = 92, bottom: int = 20) -> QPen:
    g = QLinearGradient(0, r.top(), 0, r.bottom())
    g.setColorAt(0.0, QColor(255, 255, 255, top))
    g.setColorAt(1.0, QColor(255, 255, 255, bottom))
    return QPen(QBrush(g), 1)
