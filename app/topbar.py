"""A see-through bar across the top of the screen with small pill "chips":

  left:   @your name · the app you're using (icon + name)
  center: the island (it sits in the bar's middle)
  right:  date and time · network · volume · battery · notifications

The bar itself is transparent: only the chips are drawn, and the empty parts
let clicks through. It fades away while a maximized window is in front, so
that window's title bar and buttons stay free.

Clicks open Windows' own panels: network / volume / battery -> quick settings
(Win+A), the clock and the bell -> notifications and calendar (Win+N), your
name -> Re Dynamic's settings. Scroll on the volume chip to change it.
"""
from __future__ import annotations

import ctypes
import logging
import os
import time
from ctypes import wintypes
from datetime import datetime

from PySide6.QtCore import QFileInfo, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QFileIconProvider, QWidget

from . import glass
from . import theme as T

log = logging.getLogger("personal_ui")

BAR_H = 32                  # logical px reserved at the top
CHIP_H = 22
GAP = 5
EDGE = 10

G_WIFI, G_ETH, G_OFF = "", "", ""
G_VOL = ("", "", "", "")
G_MUTE = ""
G_BELL = ""
G_USER = ""

u32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32


# ------------------------------------------------------- the focused app --- #
_names: dict[str, str] = {}


def _file_description(path: str) -> str:
    """The 'File description' from an exe's version info, e.g. 'Google Chrome'."""
    if path in _names:
        return _names[path]
    name = ""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if ver.GetFileVersionInfoW(path, 0, size, buf):
                ptr, n = ctypes.c_void_p(), wintypes.UINT()
                if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) and n.value:
                    lang, cp = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                    key = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                    if ver.VerQueryValueW(buf, key, ctypes.byref(ptr), ctypes.byref(n)) and n.value:
                        name = ctypes.wstring_at(ptr, n.value).strip("\0 ").strip()
    except Exception:
        pass
    if not name:
        name = os.path.splitext(os.path.basename(path))[0]
        name = name[:1].upper() + name[1:]
    _names[path] = name
    return name


def _exe_of(hwnd: int) -> str:
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)        # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
    finally:
        ctypes.windll.kernel32.CloseHandle(h)
    return ""


def _class_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _title_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


DESKTOP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# Windows' own pop-ups (quick settings, Start, search…): keep showing the app you were in
SHELL_EXES = {"shellhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
              "searchhost.exe", "searchapp.exe", "lockapp.exe", "textinputhost.exe"}


def _press(*vks):
    for v in vks:
        u32.keybd_event(v, 0, 0, 0)
    for v in reversed(vks):
        u32.keybd_event(v, 0, 2, 0)


# ------------------------------------------------------------------ the bar --- #
class TopBar(QWidget):
    def __init__(self, state, sysinfo, parent=None):
        super().__init__(None)
        self.state = state
        self.cfg = state.config
        self.sysinfo = sysinfo
        self.settings_callback = None
        self.own_windows: set[int] = set()       # the island etc.: not "the app you're using"
        self.setWindowTitle("Re Dynamic Top Bar")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self._info: dict = {}
        self._fg = (0, "", "Desktop", None)        # hwnd, exe, name, icon pixmap
        self._chips: list[tuple[str, QRectF]] = []
        self._hover = None
        self._icons = QFileIconProvider()
        self.reserved = 0                          # screen space taken: none (see place())
        self._faded = False
        self._minute = -1
        self._backdrop = None
        self._blur_key = None
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(180)
        sysinfo.changed.connect(self._on_info)
        state.palette_changed.connect(self.update)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)

    # ---- placement ---- #
    # No screen space is reserved: registering as a Windows "app bar" made the shell
    # re-lay out its own taskbar (one moved to the right fell back to the bottom), and
    # this build ignores a trimmed work area when maximizing. Instead the bar fades
    # away while a maximized window is in front, so its title bar stays free.
    def showEvent(self, e):
        super().showEvent(e)
        self._set_click_through(self._faded)
        self.place()

    def place(self):
        scr = self.screen() or QApplication.primaryScreen()
        geo, avail = scr.geometry(), scr.availableGeometry()
        target = QRect(avail.left(), geo.top(), avail.width(), BAR_H)   # stops where a side taskbar starts
        if self.geometry() != target:
            self.setGeometry(target)

    def _set_click_through(self, on: bool):
        hwnd = int(self.winId())
        ex = u32.GetWindowLongW(hwnd, -20) | 0x08000000             # WS_EX_NOACTIVATE: never takes focus
        ex = ex | 0x20 if on else ex & ~0x20                         # WS_EX_TRANSPARENT: clicks go through
        u32.SetWindowLongW(hwnd, -20, ex)

    def _chip_bands(self, r: QRectF):
        """Three blur windows per chip (physical px): the middle (most of it) and two
        thin caps, all inside the rounded ends; the corners get extra tint instead."""
        dpr = self.devicePixelRatioF()
        rad = r.height() / 2
        out = []
        for y0, y1, dx in ((r.top() + rad * 0.4, r.bottom() - rad * 0.4, rad * 0.2),
                           (r.top() + rad * 0.15, r.top() + rad * 0.4, rad * 0.48),
                           (r.bottom() - rad * 0.4, r.bottom() - rad * 0.15, rad * 0.48)):
            X0, Y0 = round((r.left() + dx) * dpr), round(y0 * dpr)
            X1, Y1 = round((r.right() - dx) * dpr), round(y1 * dpr)
            out.append((X0, Y0, X1 - X0, Y1 - Y0))
        return out

    def _update_blur(self, rects):
        """Real background blur behind each chip (blur windows just below the bar,
        shaped to the chips' rounded ends)."""
        key = tuple((round(r.x()), round(r.width())) for r in rects) + (self.pos().x(), self.pos().y())
        if key == self._blur_key:
            return
        self._blur_key = key
        try:
            if not rects:
                if self._backdrop is not None:
                    self._backdrop.hide()
                return
            from .winblur import BlurBackdrop
            if self._backdrop is None:
                self._backdrop = BlurBackdrop()
            bands = []
            for r in rects:
                bands += self._chip_bands(r)
            self._backdrop.update(int(self.winId()), bands)
        except Exception:
            log.debug("top bar blur failed", exc_info=True)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._blur_key = None
        if self._backdrop is not None:
            self._backdrop.hide()

    def _fade(self, out: bool):
        if out == self._faded:
            return
        self._faded = out
        self._blur_key = None
        if out and self._backdrop is not None:
            self._backdrop.hide()
        self.update()
        self._set_click_through(out)
        if out:
            self._hover = None
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0 if out else 1.0)
        self._anim.start()

    def _maximized_in_front(self, hwnd: int) -> bool:
        """A maximized (or screen-filling) window on this screen is in front."""
        if not hwnd or _class_of(hwnd) in DESKTOP_CLASSES:
            return False
        mon = u32.MonitorFromWindow(hwnd, 2)
        if mon != u32.MonitorFromWindow(int(self.winId()), 2):
            return False
        if u32.IsZoomed(hwnd):
            return True
        r = wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        dpr = self.devicePixelRatioF()
        g = self.geometry()
        return (r.top <= round(g.top() * dpr) + 2 and r.left <= round(g.left() * dpr) + 8
                and r.right >= round((g.left() + g.width()) * dpr) - 8)

    # ---- data ---- #
    def _on_info(self, info: dict):
        keys = ("conn", "volume", "battery")
        if any(info.get(k) != self._info.get(k) for k in keys):
            self._info = dict(info)
            self.update()
        else:
            self._info = dict(info)

    def _tick(self):
        """Every second: the clock, and which app is in front."""
        if not self.isVisible():
            return
        hwnd = u32.GetForegroundWindow()
        ours = not hwnd or int(hwnd) in self.own_windows or hwnd == int(self.winId())
        changed = False
        if not ours:
            if hwnd != self._fg[0]:
                before = self._fg[2]
                self._fg = self._app_for(hwnd)
                changed = self._fg[2] != before
            shell = os.path.basename(self._fg[1]).lower() in SHELL_EXES if self._fg[1] else False
            if not shell:
                self._fade(self._maximized_in_front(hwnd))
        minute = int(time.time() // 60)
        if minute != self._minute:
            self._minute, changed = minute, True
        if changed and not self._faded:
            self.update()

    def _app_for(self, hwnd: int):
        if _class_of(hwnd) in DESKTOP_CLASSES:
            return hwnd, "", "Desktop", None
        exe = _exe_of(hwnd)
        if not exe:
            return hwnd, "", _title_of(hwnd) or "Desktop", None
        base = os.path.basename(exe).lower()
        if base in SHELL_EXES:          # keep the app you were in (and the fade state)
            return (hwnd, exe, *self._fg[2:])
        if base == "applicationframehost.exe":          # Store apps: the window title is the app
            return hwnd, exe, _title_of(hwnd) or "App", None
        if base == "explorer.exe":
            name = "File Explorer"
        else:
            name = _file_description(exe)
        dpr = self.devicePixelRatioF()
        pm = self._icons.icon(QFileInfo(exe)).pixmap(QSize(14, 14), dpr)
        return hwnd, exe, name, (pm if not pm.isNull() else None)

    # ---- chips ---- #
    def _chip_specs(self):
        """(key, glyph, text, side) for every chip, left ones then right ones."""
        info = self._info
        left = []
        name = (self.cfg.get("user_name") or "").strip() or os.environ.get("USERNAME", "")
        if name:
            left.append(("user", "", f"@{name}", None))
        left.append(("app", "", self._fg[2], self._fg[3]))
        now = datetime.now()
        right = [("clock", "", f"{now:%a} {now.day} {now:%b},  {now:%H:%M}", None)]
        conn = info.get("conn") or {}
        kind = conn.get("kind")
        if kind:
            right.append(("net", {"wifi": G_WIFI, "ethernet": G_ETH}.get(kind, G_OFF), "", None))
        vol = info.get("volume")
        if vol:
            level, muted = vol
            g = G_MUTE if muted or level < 0.005 else G_VOL[min(3, int(level * 3.999))]
            right.append(("volume", g, f"{round(level * 100)}%", None))
        bat = info.get("battery")
        if bat:
            pct, plugged = bat
            idx = max(0, min(10, round(pct / 10)))
            g = chr((0xEBAB if plugged else 0xE850) + idx)
            right.append(("battery", g, f"{round(pct)}%", None))
        right.append(("bell", G_BELL, "", None))
        return left, right

    def _chip_w(self, glyph, text, pm) -> float:
        f = self._font()
        w = 2 * 9
        if pm is not None or glyph:
            w += 14
            if text:
                w += 5
        if text:
            w += QFontMetricsF(f).horizontalAdvance(text)
        return max(w, CHIP_H)

    def _font(self) -> QFont:
        return T.ui_font(8.5, QFont.Weight.DemiBold)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, right = self._chip_specs()
        y = (BAR_H - CHIP_H) / 2
        chips = []
        x = EDGE
        for spec in left:
            w = min(self._chip_w(*spec[1:]), 320)
            chips.append((spec, QRectF(x, y, w, CHIP_H)))
            x += w + GAP
        x = self.width() - EDGE
        for spec in reversed(right):
            w = self._chip_w(*spec[1:])
            x -= w
            chips.append((spec, QRectF(x, y, w, CHIP_H)))
            x -= GAP
        self._chips = [(spec[0], r) for spec, r in chips]
        frost = glass.frosted(self.cfg)
        self._update_blur([r for _, r in chips] if frost and not self._faded else [])
        bg = QColor(self.state.island_bg())
        accent = QColor(self.state.colors[0])
        f = self._font()
        for (key, glyph, text, pm), r in chips:
            hover = key == self._hover
            fill = QColor(bg)
            shape = QPainterPath()
            shape.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), CHIP_H / 2, CHIP_H / 2)
            if frost:
                fill.setAlphaF(glass.TINT + (0.14 if hover else 0.0))
                p.fillPath(shape, fill)
                glass.fill_gaps(p, shape, self._chip_bands(r), self.devicePixelRatioF(), fill, fill.alphaF())
                glass.sheen(p, shape, r)
                if hover:
                    edge = QColor(accent)
                    edge.setAlphaF(0.7)
                    p.setPen(QPen(edge, 1))
                else:
                    p.setPen(glass.rim_pen(r))
            else:
                fill.setAlphaF(0.78 if hover else 0.62)
                p.fillPath(shape, fill)
                edge = QColor(accent if hover else QColor(255, 255, 255))
                edge.setAlphaF(0.55 if hover else 0.13)
                p.setPen(QPen(edge, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(shape)
            cx = r.left() + 9
            if pm is not None:
                p.drawPixmap(QRectF(cx, r.center().y() - 7, 14, 14), pm, QRectF(pm.rect()))
                cx += 14 + 5
            elif glyph:
                p.setFont(T.icon_font(8.5))
                p.setPen(T.TEXT)
                p.drawText(QRectF(cx, r.top(), 14, r.height()), Qt.AlignmentFlag.AlignCenter, glyph)
                cx += 14 + (5 if text else 0)
            if text:
                p.setFont(f)
                p.setPen(T.TEXT)
                avail = r.right() - 9 - cx
                p.drawText(QRectF(cx, r.top(), avail + 2, r.height()), Qt.AlignmentFlag.AlignVCenter,
                           QFontMetricsF(f).elidedText(text, Qt.TextElideMode.ElideRight, avail))

    # ---- mouse ---- #
    def _chip_at(self, pos):
        for key, r in self._chips:
            if r.contains(pos):
                return key
        return None

    def mouseMoveEvent(self, e):
        key = self._chip_at(e.position())
        if key != self._hover:
            self._hover = key
            self.setCursor(Qt.CursorShape.PointingHandCursor if key else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        if self._hover:
            self._hover = None
            self.update()

    def mousePressEvent(self, e):
        key = self._chip_at(e.position())
        if key in ("net", "volume", "battery"):
            _press(0x5B, ord("A"))                    # quick settings
        elif key in ("clock", "bell"):
            _press(0x5B, ord("N"))                    # notifications + calendar
        elif key == "app":
            _press(0x5B, 0x09)                        # task view
        elif key == "user" and self.settings_callback:
            self.settings_callback()

    def wheelEvent(self, e):
        if self._chip_at(e.position()) == "volume":
            steps = e.angleDelta().y() / 120
            self.sysinfo.change_volume(0.02 * steps)
