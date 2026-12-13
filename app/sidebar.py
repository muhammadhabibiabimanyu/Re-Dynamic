"""System sidebar on the desktop edge: CPU / RAM graphs, disks, network, a
profile card with what's playing, weather, recycle bin, temperatures, volume
and battery. Dark panel with colored outline icons and pill bars.
"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import QApplication, QWidget

from . import glass
from . import theme as T
from .sysinfo import account_picture

log = logging.getLogger("personal_ui")
WM_WINDOWPOSCHANGING, SWP_NOZORDER, HWND_BOTTOM = 0x0046, 0x0004, 1


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]


WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
_user32 = ctypes.windll.user32
_user32.SetWinEventHook.restype = wintypes.HANDLE
_user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
DESKTOP_CLASSES = {"WorkerW", "Progman"}


W = 272
PAD = 20
SIDEBAR_TINT = 0.56   # frosted: a little more tint than the island, for all the small text
CYAN, TEAL, PINK = QColor("#5CE1E6"), QColor("#3DDBB0"), QColor("#FF6B8B")
BLUE, PURPLE, ORANGE = QColor("#6E8BFF"), QColor("#C77DFF"), QColor("#FF9F5A")
TEXT = QColor(245, 245, 247)
DIM = QColor(255, 255, 255, 140)
FAINT = QColor(255, 255, 255, 26)

I_CPU, I_RAM, I_DISK = "", "", ""
I_WIFI, I_ETH, I_UP, I_DOWN, I_GLOBE, I_USER = "", "", "", "", "", ""
I_THERMO, I_TRASH, I_VOL, I_MUTE, I_PLAY, I_PAUSE = "", "", "", "", "", ""
I_SUN, I_MOON, I_CLOUD, I_BOLT = "", "", "", ""


def fmt_bytes(n: float, rate: bool = False) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1000 and i < len(units) - 1:
        n /= 1024
        i += 1
    s = f"{n:.0f}" if n >= 100 or i == 0 else f"{n:.1f}"
    return f"{s} {units[i]}" + ("/s" if rate else "")


def fmt_uptime(secs: float) -> str:
    m = int(secs // 60)
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    return (f"{d}d " if d else "") + f"{h}h {m}m"


def _alpha(c: QColor, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(a)
    return c


class Sidebar(QWidget):
    def __init__(self, state, sysinfo, media_service, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = state.config
        self.sysinfo = sysinfo
        self.media = media_service
        self.data: dict = {}
        self.cpu_hist: deque = deque([0.0] * 60, maxlen=60)
        self.ram_hist: deque = deque([0.0] * 60, maxlen=60)
        self._avatar = None
        self._ip_until = 0.0
        self._hits: list[tuple[QRectF, str]] = []
        self._hover = None
        self.setWindowTitle("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.apply_settings()
        sysinfo.changed.connect(self._on_data)
        state.media_changed.connect(self.update)
        state.weather_changed.connect(self.update)
        state.palette_changed.connect(self.update)
        # like Rainmeter: come forward while the desktop is in front (Win+D), go back after
        self._desktop_up = False
        self._fg_proc = WINEVENTPROC(self._on_foreground)
        self._fg_hook = _user32.SetWinEventHook(3, 3, None, self._fg_proc, 0, 0, 0)  # FOREGROUND

    # ---- window ---- #
    def apply_settings(self):
        on_top = bool(self.cfg.get("sidebar_on_top", False))
        # "on the desktop" is done in nativeEvent (Qt's stay-on-bottom hint would block the peek)
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
                 (Qt.WindowType.WindowStaysOnTopHint if on_top else Qt.WindowType.Widget))
        visible = self.isVisible()
        self.setWindowFlags(flags)
        self.place()
        if visible:
            self.show()

    def place(self):
        scr = self.screen() or QApplication.primaryScreen()
        geo = scr.availableGeometry()
        if self._full():
            # a full-height panel docked to the screen edge, like its own window
            inset = getattr(self, "top_inset", 0)       # below the top bar's chips
            self.setFixedSize(W, geo.height() - inset)
            x = geo.left() if self._on_left() else geo.right() + 1 - W
            self.move(x, geo.top() + inset)
        else:
            # a floating rounded card, centred on the edge (below the top bar's chips)
            inset = getattr(self, "top_inset", 0)
            room = geo.height() - inset
            h = min(self._content_height(), room - 28)
            self.setFixedSize(W, h)
            x = geo.left() + 14 if self._on_left() else geo.right() - 14 - W
            self.move(x, geo.top() + inset + (room - h) // 2)
        self.update()

    def _full(self) -> bool:
        return self.cfg.get("sidebar_style", "full") == "full"

    def _on_left(self) -> bool:
        return self.cfg.get("sidebar_side", "left") == "left"

    def _content_height(self) -> int:
        n_disks = len(self.data.get("disks") or [None, None])
        return int(PAD + 2 * 80 + n_disks * 40 + 8 + 5 * 22 + 14 + 100 + 14 + 3 * 54 + 50 + PAD)

    def _on_data(self, d: dict):
        n_before = len(self.data.get("disks") or [None, None])
        self.data = d
        self.cpu_hist.append(d.get("cpu", 0.0))
        self.ram_hist.append(d.get("ram", 0.0))
        if len(d.get("disks") or [None, None]) != n_before:
            self.place()
        if self.isVisible():
            self.update()

    # ---- input ---- #
    def _hit(self, pos) -> str | None:
        for r, name in self._hits:
            if r.contains(pos):
                return name
        return None

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def mousePressEvent(self, e):
        h = self._hit(e.position())
        if h == "play":
            self.media.play_pause()
        elif h == "ip":
            self._ip_until = time.monotonic() + 6
            QTimer.singleShot(6100, self.update)
            self.update()
        elif h == "bin":
            import os
            os.startfile("shell:RecycleBinFolder")
        elif h == "volume":
            self.sysinfo.toggle_mute()

    def wheelEvent(self, e):
        if self._hit(e.position()) == "volume":
            self.sysinfo.change_volume(0.02 if e.angleDelta().y() > 0 else -0.02)

    # ---- painting helpers ---- #
    def _icon(self, p: QPainter, glyph: str, x: float, cy: float, col: QColor, size: float = 12.5):
        p.setPen(col)
        p.setFont(T.icon_font(size))
        box = size * 2.0
        p.drawText(QRectF(x, cy - box / 2, box, box), Qt.AlignmentFlag.AlignCenter, glyph)

    def _text(self, p, rect, text, font, col, align=Qt.AlignmentFlag.AlignVCenter):
        p.setFont(font)
        p.setPen(col)
        fm = QFontMetricsF(font)
        p.drawText(rect, align, fm.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))

    def _pill(self, p: QPainter, r: QRectF, frac: float, col: QColor):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(col, 0.18))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        w = max(r.height(), r.width() * max(0.0, min(1.0, frac)))
        p.setBrush(col)
        p.drawRoundedRect(QRectF(r.x(), r.y(), w, r.height()), r.height() / 2, r.height() / 2)

    def _graph(self, p: QPainter, r: QRectF, values, col: QColor):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(col, 0.08))
        p.drawRoundedRect(r, 10, 10)
        vals = list(values)
        n = len(vals)
        inner = r.adjusted(2, 6, -2, -2)
        pts = [QPointF(inner.left() + inner.width() * i / (n - 1),
                       inner.bottom() - inner.height() * min(100.0, v) / 100.0) for i, v in enumerate(vals)]
        line = QPainterPath(pts[0])
        for a, b in zip(pts, pts[1:]):
            mid = (a.x() + b.x()) / 2
            line.cubicTo(QPointF(mid, a.y()), QPointF(mid, b.y()), b)
        area = QPainterPath(line)
        area.lineTo(inner.right(), r.bottom())
        area.lineTo(inner.left(), r.bottom())
        area.closeSubpath()
        clip = QPainterPath()
        clip.addRoundedRect(r, 10, 10)
        p.save()
        p.setClipPath(clip)
        p.fillPath(area, _alpha(col, 0.28))
        p.setPen(QPen(col, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        p.restore()

    def _row(self, p, y, glyph, col, label, value, h=22.0, hit=None):
        cy = y + h / 2
        self._icon(p, glyph, PAD - 4, cy, col, 10.5)
        f = T.ui_font(9)
        self._text(p, QRectF(PAD + 24, y, 90, h), label, f, DIM)
        vf = T.ui_font(9, QFont.Weight.DemiBold)
        r = QRectF(PAD + 110, y, W - 2 * PAD - 110, h)
        self._text(p, r, value, vf, TEXT if hit != self._hover else col,
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        if hit:
            self._hits.append((QRectF(PAD, y, W - 2 * PAD, h), hit))

    def _big_row(self, p, y, glyph, col, big, unit, right1, right2, hit=None, h=54.0):
        cy = y + h / 2
        if hit and hit == self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 12))
            p.drawRoundedRect(QRectF(PAD - 8, y + 2, W - 2 * PAD + 16, h - 4), 12, 12)
        self._icon(p, glyph, PAD - 6, cy, col, 17)
        fb = T.ui_font(21, QFont.Weight.Light, display=True)
        bw = QFontMetricsF(fb).horizontalAdvance(big)
        p.setFont(fb)
        p.setPen(TEXT)
        p.drawText(QRectF(PAD + 40, y, bw + 4, h), Qt.AlignmentFlag.AlignVCenter, big)
        if unit:
            self._text(p, QRectF(PAD + 42 + bw, y + 4, 40, h - 4), unit, T.ui_font(10), DIM)
        rx = PAD + 40 + bw + 34
        rw = W - PAD - rx
        a = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self._text(p, QRectF(rx, cy - 18, rw, 18), right1, T.ui_font(8.8, QFont.Weight.DemiBold), TEXT, a)
        self._text(p, QRectF(rx, cy, rw, 18), right2, T.ui_font(8.5), DIM, a)
        if hit:
            self._hits.append((QRectF(PAD - 8, y, W - 2 * PAD + 16, h), hit))

    # ---- paint ---- #
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self._hits = []
        bg = self.state.island_bg()
        frost = glass.frosted(self.cfg)
        if self._full():
            # frosted: tint over real blur; solid otherwise, so desktop widgets don't show through
            bg.setAlphaF(SIDEBAR_TINT if frost else 1.0)
            p.fillRect(self.rect(), bg)
            if frost:
                shape = QPainterPath()
                shape.addRect(QRectF(self.rect()))
                glass.sheen(p, shape, QRectF(0, 0, W, 260), 0.8)
            # one edge line on the side facing the desktop
            edge = W - 0.5 if self._on_left() else 0.5
            p.setPen(QPen(QColor(255, 255, 255, 40 if frost else 22), 1))
            p.drawLine(QPointF(edge, 0), QPointF(edge, self.height()))
        else:
            card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            shape = QPainterPath()
            shape.addRoundedRect(card, 22, 22)
            if frost:
                bg.setAlphaF(SIDEBAR_TINT)
                p.fillPath(shape, bg)
                from .winblur import shape_bands
                glass.fill_gaps(p, shape, shape_bands(0.5, 0.5, self.width() - 0.5, self.height() - 0.5,
                                                      22, 22, self.devicePixelRatioF()),
                                self.devicePixelRatioF(), bg, SIDEBAR_TINT)
                glass.sheen(p, shape, QRectF(card.left(), card.top(), card.width(), 260), 0.8)
                p.setPen(glass.rim_pen(QRectF(card.left(), card.top(), card.width(), 300), 80, 24))
            else:
                bg.setAlphaF(max(0.92, min(1.0, float(self.cfg.get("island_opacity", 70)) / 100)))
                p.fillPath(shape, bg)
                p.setPen(QPen(QColor(255, 255, 255, 18), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(shape)
        self._sync_blur(frost)
        d = self.data
        iw = W - 2 * PAD
        # spread the spare height evenly between the sections, with a faint divider in each gap
        gap = max(0.0, self.height() - self._content_height()) / 6
        y = PAD + gap / 2

        def section_gap(y, before=0.0):
            # `before` = fixed space already left above, so the divider sits mid-gap
            if gap >= 16:
                mid = y - before + (before + gap) / 2
                p.setPen(QPen(QColor(255, 255, 255, 20), 1))
                p.drawLine(QPointF(PAD, mid), QPointF(W - PAD, mid))
            return y + gap

        # CPU / RAM graphs
        def graph_block(y, glyph, col, label, value, hist):
            self._icon(p, glyph, PAD - 5, y + 10, col, 11.5)
            self._text(p, QRectF(PAD + 24, y, 80, 20), label, T.ui_font(9.5, QFont.Weight.DemiBold), TEXT)
            self._text(p, QRectF(PAD + 80, y, iw - 80, 20), value, T.ui_font(9, QFont.Weight.DemiBold), col,
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            self._graph(p, QRectF(PAD, y + 26, iw, 42), hist, col)
            return y + 80

        y = graph_block(y, I_CPU, CYAN, "CPU", f"{d.get('cpu', 0):.0f}%", self.cpu_hist)
        ram = d.get("ram", 0)
        used = d.get("ram_used")
        ram_txt = f"{ram:.0f}%" + (f"  ·  {fmt_bytes(used)} / {fmt_bytes(d['ram_total'])}" if used else "")
        y = graph_block(y, I_RAM, PURPLE, "RAM", ram_txt, self.ram_hist)
        y = section_gap(y, 12)

        # disks
        for disk in d.get("disks") or []:
            name = disk["drive"]
            if disk["label"] and disk["label"].lower() not in ("new volume", "local disk"):
                name += f"  {disk['label']}"
            col = PINK if disk["percent"] >= 90 else BLUE
            self._icon(p, I_DISK, PAD - 5, y + 9, col, 10.5)
            self._text(p, QRectF(PAD + 24, y, 110, 18), name, T.ui_font(9, QFont.Weight.DemiBold), TEXT)
            self._text(p, QRectF(PAD + 100, y, iw - 100, 18),
                       f"{disk['percent']:.0f}% of {fmt_bytes(disk['total'])}", T.ui_font(8.5), DIM,
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            self._pill(p, QRectF(PAD, y + 23, iw, 7), disk["percent"] / 100, col)
            y += 40
        y += 8
        y = section_gap(y, 18)

        # network
        conn = d.get("conn") or {"kind": "offline", "name": "…"}
        sig = f"  {conn['signal']}%" if conn.get("signal") else ""
        self._row(p, y, I_WIFI if conn["kind"] == "wifi" else I_ETH, TEAL,
                  "Wi-Fi" if conn["kind"] == "wifi" else "Network", conn["name"] + sig)
        y += 22
        self._row(p, y, I_UP, TEAL, "Upload",
                  f"{fmt_bytes(d.get('up', 0), True)}  »  {fmt_bytes(d.get('sent', 0))}")
        y += 22
        self._row(p, y, I_DOWN, TEAL, "Download",
                  f"{fmt_bytes(d.get('down', 0), True)}  »  {fmt_bytes(d.get('recv', 0))}")
        y += 22
        ip = d.get("ip") or "—"
        if ip != "—" and time.monotonic() > self._ip_until and not self.cfg.get("sidebar_show_ip", False):
            parts = ip.split(".")
            ip = ".".join(parts[:2] + ["xx", "xxx"])
        self._row(p, y, I_GLOBE, TEAL, "IP address", ip, hit="ip")
        y += 22
        self._row(p, y, I_USER, TEAL, "Users active", str(d.get("users", 1)))
        y += 22 + 14
        y = section_gap(y, 14)

        # profile card
        card = QRectF(PAD - 6, y, iw + 12, 100)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 13))
        p.drawRoundedRect(card, 14, 14)
        av = QRectF(card.left() + 12, card.top() + 14, 62, 62)
        self._paint_avatar(p, av)
        tx = av.right() + 14
        tw = card.right() - 12 - tx
        name = self.cfg.get("user_name") or self._login()
        self._text(p, QRectF(tx, card.top() + 12, tw, 18), name, T.ui_font(10.5, QFont.Weight.DemiBold), TEXT)
        self._text(p, QRectF(tx, card.top() + 30, tw, 16), d.get("os", "Windows"), T.ui_font(8.5), DIM)
        boot = d.get("boot")
        self._text(p, QRectF(tx, card.top() + 46, tw, 16),
                   f"up {fmt_uptime(time.time() - boot)}" if boot else "", T.ui_font(8.5), DIM)
        pen = QPen(QColor(255, 255, 255, 50), 1, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawLine(QPointF(tx, card.top() + 67), QPointF(card.right() - 12, card.top() + 67))
        m = self.state.media
        play_r = QRectF(tx - 2, card.top() + 72, tw + 4, 22)
        if m.get("active"):
            col = PINK if self._hover == "play" else TEXT
            self._icon(p, I_PAUSE if m.get("playing") else I_PLAY, tx - 6, play_r.center().y(), PINK, 9)
            self._text(p, QRectF(tx + 18, play_r.top(), tw - 18, 22), m.get("title") or "Unknown",
                       T.ui_font(9, QFont.Weight.DemiBold), col)
            self._hits.append((play_r, "play"))
        else:
            self._icon(p, I_PLAY, tx - 6, play_r.center().y(), DIM, 9)
            self._text(p, QRectF(tx + 18, play_r.top(), tw - 18, 22), "Nothing playing", T.ui_font(9), DIM)
        y += 100 + 14
        y = section_gap(y, 14)

        # weather
        w = self.state.weather
        if w.get("ok"):
            glyph, col = self._weather_glyph(w)
            self._big_row(p, y, glyph, col, f"{round(w['temp'])}°", w.get("unit", "°C")[-1:],
                          w.get("place", ""), w.get("label", ""))
        else:
            self._big_row(p, y, I_CLOUD, CYAN, "--", "", "Weather", "Not loaded yet")
        y += 54
        # recycle bin
        size, items = d.get("bin") or (0, 0)
        big = fmt_bytes(size).split(" ")
        self._big_row(p, y, I_TRASH, ORANGE, big[0], big[1] if len(big) > 1 else "", "Recycle bin",
                      f"{items} file{'s' if items != 1 else ''} inside", hit="bin")
        y += 54
        # temperatures
        temp = d.get("cpu_temp")
        gpu = d.get("gpu")
        cores = f"{d.get('cores', 0)} cores"
        sub = f"{cores}  ·  GPU {gpu[1]:.0f}°" if gpu else cores
        self._big_row(p, y, I_THERMO, PINK, f"{temp:.0f}°" if temp else "--", "C",
                      d.get("cpu_name", "CPU"), sub)
        y += 54
        y = section_gap(y)
        # volume and battery
        cy = y + 25
        vol = d.get("volume")
        vtxt = "--" if vol is None else ("Muted" if vol[1] else f"{round(vol[0] * 100)}%")
        hov = self._hover == "volume"
        self._icon(p, I_MUTE if vol and vol[1] else I_VOL, PAD - 6, cy, TEAL, 15)
        fb = T.ui_font(17, QFont.Weight.Light, display=True)
        self._text(p, QRectF(PAD + 32, y, 90, 50), vtxt, fb, TEAL if hov else TEXT)
        self._hits.append((QRectF(PAD - 8, y, iw / 2, 50), "volume"))
        bat = d.get("battery")
        if bat:
            pct, plugged = bat
            level = max(0, min(10, round(pct / 10)))
            glyph = chr((0xEBAB if plugged else 0xEBA0) + level)
            bcol = PINK if pct <= 20 and not plugged else PURPLE
            bx = PAD + iw / 2 + 6
            self._icon(p, glyph, bx - 6, cy, bcol, 15)
            self._text(p, QRectF(bx + 32, y, 90, 50), f"{pct:.0f}%", fb, TEXT)

    def _paint_avatar(self, p: QPainter, r: QRectF):
        if self._avatar is None:
            path = self.cfg.get("sidebar_avatar") or account_picture()
            img = QImage(str(path)) if path else QImage()
            self._avatar = img if not img.isNull() else False
        clip = QPainterPath()
        clip.addRoundedRect(r, 12, 12)
        p.save()
        p.setClipPath(clip)
        if self._avatar:
            img = self._avatar.scaled(int(r.width() * 2), int(r.height() * 2),
                                      Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                      Qt.TransformationMode.SmoothTransformation)
            p.drawImage(r, img, QRectF(0, 0, img.width(), img.height()))
        else:
            p.fillRect(r, _alpha(PINK, 0.25))
            self._icon(p, I_USER, r.left() + r.width() / 2 - 22, r.center().y(), PINK, 22)
        p.restore()

    @staticmethod
    def _login() -> str:
        import os
        return os.environ.get("USERNAME", "You")

    def _weather_glyph(self, w: dict) -> tuple[str, QColor]:
        label = (w.get("label") or "").lower()
        hour = time.localtime().tm_hour
        if "thunder" in label or "storm" in label:
            return I_BOLT, ORANGE
        if any(k in label for k in ("rain", "drizzle", "shower", "cloud", "overcast", "fog", "mist")):
            return I_CLOUD, CYAN
        return (I_SUN, ORANGE) if 6 <= hour < 18 else (I_MOON, CYAN)

    def nativeEvent(self, event_type, message):
        """Keep it under every window (on the desktop) unless it's peeking or on top."""
        if event_type == b"windows_generic_MSG" and not self.cfg.get("sidebar_on_top", False) \
                and not getattr(self, "_peeking", False) and not self._desktop_up:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_WINDOWPOSCHANGING:
                pos = WINDOWPOS.from_address(msg.lParam)
                if not pos.flags & SWP_NOZORDER or pos.hwndInsertAfter != HWND_BOTTOM:
                    pos.hwndInsertAfter = HWND_BOTTOM
                    pos.flags &= ~SWP_NOZORDER
        return False, 0

    def _on_foreground(self, hook, event, hwnd, *rest):
        try:
            if not hwnd or not self.isVisible() or int(hwnd) == int(self.winId()):
                return
            cls = ctypes.create_unicode_buffer(64)
            _user32.GetClassNameW(hwnd, cls, 64)
            up = cls.value in DESKTOP_CLASSES
            if up == self._desktop_up or self.cfg.get("sidebar_on_top", False):
                return
            self._desktop_up = up
            if up:
                self._set_z(-1)                          # desktop shown: in front of it
            elif not getattr(self, "_peeking", False):
                self._set_z(-2)
                self._set_z(HWND_BOTTOM)                 # a window is back: behind it again
        except Exception:
            log.debug("sidebar foreground check failed", exc_info=True)

    def showEvent(self, e):
        if not self.cfg.get("sidebar_on_top", False):
            QTimer.singleShot(0, lambda: self._set_z(HWND_BOTTOM))

    def hideEvent(self, e):
        super().hideEvent(e)
        if getattr(self, "_backdrop", None) is not None:
            self._backdrop.hide()
        self._blur_at = 0.0

    # ---- frosted glass: real blur just below the sidebar ---- #
    def _sync_blur(self, on: bool, force: bool = False):
        """Keep the blur windows right under the sidebar. Its place in the
        stacking order changes a lot (behind windows, in front of the desktop,
        peeking), so this re-asserts it after each change and every few seconds."""
        backdrop = getattr(self, "_backdrop", None)
        if not on or not self.isVisible():
            if backdrop is not None:
                backdrop.hide()
            return
        now = time.monotonic()
        key = (self.x(), self.y(), self.width(), self.height(), self._full())
        if not force and key == getattr(self, "_blur_key", None) and now - getattr(self, "_blur_at", 0.0) < 5.0:
            return
        self._blur_key, self._blur_at = key, now
        try:
            from .winblur import BlurBackdrop, shape_bands
            if backdrop is None:
                backdrop = self._backdrop = BlurBackdrop(topmost=False)
            if self._full():
                dpr = self.devicePixelRatioF()
                rects = [(0, 0, round(self.width() * dpr), round(self.height() * dpr))]
            else:
                rects = shape_bands(0.5, 0.5, self.width() - 0.5, self.height() - 0.5, 22, 22,
                                    self.devicePixelRatioF())
            backdrop.update(int(self.winId()), rects)
        except Exception:
            log.debug("sidebar blur failed", exc_info=True)
            self._backdrop = None

    # ---- Win+Alt+S: bring it in front of your windows for a moment ---- #
    def peek(self, seconds: float = 8.0):
        if not self.isVisible():
            self.show()
        if getattr(self, "_peeking", False):
            self._end_peek()
            return
        self._peeking = True
        log.info("sidebar peek")
        self._set_z(-1)                      # HWND_TOPMOST
        QTimer.singleShot(int(seconds * 1000), self._end_peek)

    def _end_peek(self):
        if not getattr(self, "_peeking", False):
            return
        self._peeking = False
        if not self.cfg.get("sidebar_on_top", False) and not self._desktop_up:
            self._set_z(-2)                  # HWND_NOTOPMOST
            self._set_z(1)                   # HWND_BOTTOM: back on the desktop

    def _set_z(self, after: int):
        flags = 0x0001 | 0x0002 | 0x0010     # NOSIZE | NOMOVE | NOACTIVATE
        ctypes.windll.user32.SetWindowPos(int(self.winId()), ctypes.c_void_p(after), 0, 0, 0, 0, flags)
        QTimer.singleShot(0, lambda: self._sync_blur(glass.frosted(self.cfg), force=True))

    def reload_avatar(self):
        self._avatar = None
        self.update()
