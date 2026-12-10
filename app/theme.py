"""Fonts, colours and small drawing helpers shared by the widgets."""
from __future__ import annotations

import colorsys

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPixmap

ACCENT_FALLBACK = QColor("#E81123")  # your Windows accent colour
ISLAND_BG = QColor(8, 8, 10, 246)
CARD_BG = QColor(255, 255, 255, 14)
TEXT = QColor(245, 245, 247)
TEXT_DIM = QColor(255, 255, 255, 140)
TEXT_FAINT = QColor(255, 255, 255, 80)

# Segoe Fluent Icons (Windows 11) glyphs
ICON_PREV = ""
ICON_PLAY = ""
ICON_PAUSE = ""
ICON_NEXT = ""
ICON_ADD = ""
ICON_DELETE = ""
ICON_CHECK = ""
ICON_HOME = ""
ICON_TASKS = ""
ICON_MUSIC = ""
ICON_CAL = ""
ICON_SETTINGS = ""


def _family(*candidates: str) -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return candidates[-1]


_fonts: dict = {}


def ui_font(size: float, weight: QFont.Weight = QFont.Weight.Normal, display: bool = False) -> QFont:
    if "ui" not in _fonts:
        _fonts["ui"] = _family("Segoe UI Variable Text", "Segoe UI")
        _fonts["display"] = _family("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI")
    f = QFont(_fonts["display" if display else "ui"])
    f.setPointSizeF(size)
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def icon_font(size: float) -> QFont:
    if "icons" not in _fonts:
        _fonts["icons"] = _family("Segoe Fluent Icons", "Segoe MDL2 Assets")
    f = QFont(_fonts["icons"])
    f.setPointSizeF(size)
    return f


def emoji_font(size: float) -> QFont:
    f = QFont(_family("Segoe UI Emoji", "Segoe UI"))
    f.setPointSizeF(size)
    return f


def dark_tint(color: QColor) -> QColor:
    """A dark background in the colour's hue: white text stays easy to read."""
    h, s, v, _ = color.getHsvF()
    if h < 0 or s < 0.08:                      # greyish wallpaper: neutral dark
        return QColor(ISLAND_BG)
    out = QColor.fromHsvF(h, min(0.72, s * 0.9), 0.26)
    out.setAlpha(ISLAND_BG.alpha())
    return out


def behind_tint(avg: QColor) -> QColor:
    """Island background for what's behind it: same hue, always dark enough for
    white text. Light windows give a soft dark grey, dark ones near-black."""
    h, s, v, _ = avg.getHsvF()
    lum = 0.2126 * avg.redF() + 0.7152 * avg.greenF() + 0.0722 * avg.blueF()
    if h < 0 or s < 0.12:
        out = QColor.fromHsvF(0.66, 0.06, 0.07 + 0.19 * lum)
    else:
        out = QColor.fromHsvF(h, min(0.7, s * 0.9), 0.12 + 0.16 * lum + 0.06 * s)
    out.setAlpha(ISLAND_BG.alpha())
    return out


def average_color(images) -> QColor | None:
    r = g = b = n = 0
    for img in images:
        if img is None or img.isNull():
            continue
        small = img.scaled(8, 4, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        for y in range(small.height()):
            for x in range(small.width()):
                c = small.pixelColor(x, y)
                r, g, b, n = r + c.red(), g + c.green(), b + c.blue(), n + 1
    return QColor(r // n, g // n, b // n) if n else None


def palette_from_image(img: QImage | None) -> tuple[QColor, QColor]:
    """Pick two vivid colours from album art (primary, secondary)."""
    if img is None or img.isNull():
        return ACCENT_FALLBACK, ACCENT_FALLBACK.lighter(140)
    small = img.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    buckets: dict[int, list] = {}
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            h, s, v = colorsys.rgb_to_hsv(c.redF(), c.greenF(), c.blueF())
            if v < 0.18 or s < 0.18:
                continue
            bucket = int(h * 12) % 12
            score = s * v
            entry = buckets.setdefault(bucket, [0.0, 0.0, 0.0, 0.0, 0])
            entry[0] += h
            entry[1] += s
            entry[2] += v
            entry[3] += score
            entry[4] += 1
    if not buckets:
        # Greyscale cover: use a soft white.
        return QColor(235, 235, 240), QColor(160, 160, 170)
    ranked = sorted(buckets.values(), key=lambda e: e[3], reverse=True)

    def make(entry, boost=1.0):
        n = entry[4]
        h, s, v = entry[0] / n, entry[1] / n, entry[2] / n
        s = min(1.0, max(0.55, s * 1.15))
        v = min(1.0, max(0.85, v * boost))
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
        return QColor.fromRgbF(r, g, b)

    primary = make(ranked[0])
    if len(ranked) > 1 and ranked[1][3] > ranked[0][3] * 0.25:
        secondary = make(ranked[1])
    else:
        h, s, v, _ = primary.getHsvF()
        secondary = QColor.fromHsvF((h + 0.08) % 1.0, max(0.3, s * 0.7), 1.0)
    return primary, secondary


def rounded_pixmap(img: QImage, size: int, radius: float, dpr: float) -> QPixmap:
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    scaled = img.scaled(int(size * dpr), int(size * dpr),
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation)
    # centre-crop
    x = (scaled.width() - int(size * dpr)) / 2 / dpr
    y = (scaled.height() - int(size * dpr)) / 2 / dpr
    p.drawImage(QRectF(-x, -y, scaled.width() / dpr, scaled.height() / dpr), scaled)
    p.end()
    return px


def app_icon() -> QIcon:
    """Small pill icon for the tray, drawn in code."""
    icon = QIcon()
    for s in (16, 24, 32, 48, 64):
        px = QPixmap(s, s)
        px.fill(Qt.GlobalColor.transparent)
        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 22))
        p.drawRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92), s * 0.24, s * 0.24)
        p.setBrush(QColor(250, 250, 250))
        p.drawRoundedRect(QRectF(s * 0.18, s * 0.38, s * 0.64, s * 0.24), s * 0.12, s * 0.12)
        p.setBrush(ACCENT_FALLBACK)
        p.drawEllipse(QRectF(s * 0.62, s * 0.42, s * 0.16, s * 0.16))
        p.end()
        icon.addPixmap(px)
    return icon
