"""The search menu: opens with the Windows key (or the Start button) in place of
the Start menu, in the island's frosted glass.

Empty: a list of your pinned apps (the taskbar's, until you change them), the ones
you use most, and recent files. "All apps" lists everything from A to Z.
Typing: apps, settings, files, sums, commands and a web search, best match first.
Arrow keys + Enter, or click. Right-click an app to pin it, run it as administrator
or find its file. Esc, the Windows key again, or a click elsewhere closes it.

What it can find is in search.py; what notices the Windows key is in winkey.py.
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from bisect import bisect_right
from ctypes import wintypes

from PySide6.QtCore import QEvent, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu, QWidget

from . import glass
from . import theme as T
from . import winkey
from .search import APPS, Finder, Item, results, taskbar_pins

log = logging.getLogger("personal_ui")

W, H = 460, 440                        # logical px
RADIUS = 18
PAD = 14
SEARCH_H = 40
TOP = PAD + SEARCH_H + 10              # where the list starts
FOOT_H = 46
ROW_H = 38
HEAD_H = 28                            # a section's name between rows
MOST_USED = 8

G_SEARCH, G_CLEAR, G_USER = "", "", ""
G_RIGHT, G_LEFT = "", ""
POWER = (("lock", "", "Lock"), ("sleep", "", "Sleep"),
         ("restart", "", "Restart"), ("shutdown", "", "Shut down"))
CONFIRM = {"restart": "restart", "shutdown": "shut down", "signout": "sign out"}
KINDS = {"app": "App", "file": "File", "setting": "Setting", "calc": "Result", "web": "Web", "cmd": "Command"}
MENU_QSS = ("QMenu{background:#262238;color:#F5F5F7;border:1px solid rgba(255,255,255,40);"
            "border-radius:8px;padding:5px;}QMenu::item{padding:6px 22px 6px 12px;border-radius:5px;}"
            "QMenu::item:selected{background:rgba(255,255,255,32);}")

u32 = ctypes.WinDLL("user32")
u32.SetForegroundWindow.argtypes = [wintypes.HWND]
u32.GetForegroundWindow.restype = wintypes.HWND
u32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]


def run_command(name: str):
    """Lock, sleep, restart… (the menu has already asked when it matters)."""
    if name == "lock":
        u32.LockWorkStation()
    elif name == "sleep":
        ctypes.WinDLL("powrprof").SetSuspendState(0, 0, 0)
    elif name in ("restart", "shutdown", "signout"):
        args = {"restart": ["/r", "/t", "0"], "shutdown": ["/s", "/t", "0"], "signout": ["/l"]}[name]
        subprocess.Popen(["shutdown", *args], creationflags=0x08000000)


class SearchMenu(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(None)
        self.state = state
        self.cfg = state.config
        self.settings_callback = None
        self.setWindowTitle("Re Dynamic Search")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFixedSize(W, H)

        self.apps: list[Item] = []
        self.usage: dict[str, int] = {}
        self.recent: list[Item] = []
        self._rows: list[Item] = []      # everything in the list…
        self._heads: dict[int, str] = {}  # …and the section names above some of them
        self._ys: list[float] = []       # where each row starts
        self._pinned: list[Item] = []
        self._most: list[Item] = []
        self._pins: list[str] = []
        self._files: tuple[str, list[Item]] = ("", [])
        self._icons: dict[str, QPixmap] = {}
        self._all = False                # the A-Z list of every app
        self._sel = 0                    # highlighted row
        self._hover = None               # a button under the mouse
        self._scroll = self._total = 0.0
        self._armed = None               # restart / shut down: waiting for the second click
        self._menu_open = False
        self._backdrop = None
        self._avatar = (None, None)
        self._accent = QColor(255, 255, 255)
        self._hits: list[tuple[object, QRectF]] = []
        self._catcher: subprocess.Popen | None = None
        self._script = ""

        self.edit = QLineEdit(self)
        self.edit.setFrame(False)
        self.edit.setFont(T.ui_font(11))
        self.edit.setPlaceholderText("Search apps, files and settings")
        self.edit.setStyleSheet("QLineEdit{background:transparent;border:none;color:#F5F5F7;"
                                "selection-background-color:rgba(255,255,255,70);}")
        pal = self.edit.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(255, 255, 255, 110))
        self.edit.setPalette(pal)
        self.edit.setGeometry(PAD + 38, PAD, W - 2 * PAD - 76, SEARCH_H)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(110)
        self._disarm = QTimer(self)
        self._disarm.setSingleShot(True)
        self._disarm.timeout.connect(self._clear_armed)
        self._watch = QTimer(self)       # restarts the key catcher if it ever stops
        self._watch.timeout.connect(self._keep_catcher)

        self.finder = Finder(self)
        self.finder.apps_ready.connect(self._on_apps)
        self.finder.recent_ready.connect(self._on_recent)
        self.finder.files_ready.connect(self._on_files)
        self.finder.icon_ready.connect(self._on_icon)
        state.palette_changed.connect(self.update)
        self.finder.refresh()

    # ---- the Windows key ---- #
    def start_catching(self, script: str):
        self._script = script
        self._keep_catcher()
        self._watch.start(5000)

    def _keep_catcher(self):
        if self._catcher is not None and self._catcher.poll() is None:
            return
        if self._catcher is not None:
            log.warning("search menu: the key catcher stopped (%s), starting it again", self._catcher.returncode)
        try:
            self._catcher = winkey.spawn(int(self.winId()), self._script)
        except OSError:
            log.exception("search menu: could not start the key catcher")

    def nativeEvent(self, kind, message):
        if kind == b"windows_generic_MSG":
            if wintypes.MSG.from_address(int(message)).message == winkey.WM_OPEN:
                QTimer.singleShot(0, self.toggle)
                return True, 0
        return False, 0

    # ---- open / close ---- #
    def toggle(self):
        if self.isVisible():
            self.close_menu()
        else:
            self.open_menu()

    def open_menu(self):
        self._all, self._sel, self._scroll, self._hover, self._armed = False, 0, 0.0, None, None
        self.edit.clear()
        self._rebuild()
        self._place()
        self.finder.refresh()
        self._fade.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self._blur()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._focus()
        QTimer.singleShot(80, self._focus)

    def _focus(self):
        """Take the keyboard. Windows only lets a program do that right after input of
        its own, so an empty mouse event goes first."""
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        if u32.GetForegroundWindow() != hwnd:
            nudge = winkey.INPUT(type=0)
            winkey.u32.SendInput(1, ctypes.byref(nudge), ctypes.sizeof(nudge))
            u32.SetForegroundWindow(hwnd)
        self.activateWindow()
        self.edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def close_menu(self):
        self._fade.stop()
        if self._backdrop is not None:
            self._backdrop.hide()
        self.hide()

    def _place(self):
        """Floating in the middle of the screen the mouse is on."""
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        self.setGeometry(QRect(a.center().x() - W // 2, a.center().y() - H // 2, W, H))

    def _blur(self):
        if not glass.frosted(self.cfg):
            return
        try:
            from .winblur import BlurBackdrop
            if self._backdrop is None:
                self._backdrop = BlurBackdrop()
            self._backdrop.update(int(self.winId()), self._bands())
        except Exception:
            log.debug("search menu blur failed", exc_info=True)

    def _bands(self):
        from .winblur import shape_bands
        return shape_bands(0, 0, W, H, RADIUS, RADIUS, self.devicePixelRatioF())

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            QTimer.singleShot(0, self._maybe_close)

    def _maybe_close(self):
        if self.isVisible() and not self._menu_open and not self.isActiveWindow():
            self.close_menu()

    # ---- what's shown ---- #
    def _on_apps(self, apps, usage):
        self.apps, self.usage = apps, usage
        self._sort_apps()
        self._rebuild()

    def _sort_apps(self):
        pins = self.cfg.get("search_pins")
        self._pins = list(pins) if isinstance(pins, list) else taskbar_pins()
        by_name = {a.title.lower(): a for a in self.apps}
        self._pinned = [by_name[n] for n in self._pins if n in by_name]
        most = [a for a in self.apps if self.usage.get(a.target.lower(), 0) > 0 and a not in self._pinned]
        self._most = sorted(most, key=lambda a: -self.usage[a.target.lower()])[:MOST_USED]
        for it in self._pinned + self._most:    # so their icons are there when it opens
            self.finder.want_icon(it.icon_key)

    def _on_recent(self, items):
        self.recent = items
        for it in items:
            self.finder.want_icon(it.icon_key)
        self._rebuild()

    def _on_files(self, query, items):
        self._files = (query, items)
        if query == self.edit.text().strip():
            self._rebuild()

    def _on_icon(self, key, img: QImage):
        if len(self._icons) > 400:              # a long scroll through everything: start over
            self._icons.clear()
            self.finder.forget_icons()
        self._icons[key] = QPixmap.fromImage(img)
        if self.isVisible():
            self.update()

    def _on_text(self, _):
        q = self.edit.text().strip()
        self._sel, self._scroll, self._armed = 0, 0.0, None
        if q:
            self._all = False
            self.finder.find_files(q)
        self._rebuild()

    def _rebuild(self):
        q = self.edit.text().strip()
        self._heads = {}
        if q:
            had, files = self._files
            if had != q:            # files found for "repo" still count while "repor" is looked up
                files = [f for f in files if q.lower() in f.title.lower()] if had and q.startswith(had) else []
            room = int(self._list_rect().height() // ROW_H)
            self._rows = results(q, self.apps, self.usage, files, self.cfg.get("search_web", "google"), room)
        elif self._all:
            self._rows, last = self.apps, None
            for i, a in enumerate(self.apps):
                c = a.title[:1].upper()
                c = c if "A" <= c <= "Z" else "0\u20139" if c.isdigit() else "Other"
                if c != last:
                    self._heads[i] = last = c
        else:
            self._rows = []
            for name, items in (("Pinned", self._pinned), ("Most used", self._most), ("Recent files", self.recent)):
                if items:
                    self._heads[len(self._rows)] = name
                    self._rows = self._rows + items
        # the first section's name has its own line above the list, where it stays put
        y, self._ys = 0.0, []
        for i in range(len(self._rows)):
            y += HEAD_H if i and i in self._heads else 0
            self._ys.append(y)
            y += ROW_H
        self._total = y
        self._sel = max(0, min(self._sel, len(self._rows) - 1))
        self._scroll = max(0.0, min(self._scroll, self._total - self._list_rect().height()))
        self.update()

    def _typing(self) -> bool:
        return bool(self.edit.text().strip())

    def _current(self) -> Item | None:
        return self._rows[self._sel] if 0 <= self._sel < len(self._rows) else None

    def _list_rect(self) -> QRectF:
        top = TOP + (0 if self._typing() else 28)
        return QRectF(PAD, top, W - 2 * PAD, H - FOOT_H - top - 6)

    # ---- doing things ---- #
    def _run(self, item: Item | None, admin: bool = False):
        if item is None:
            return
        if item.kind == "calc":
            QApplication.clipboard().setText(item.target.replace(",", ""))
            self.close_menu()
        elif item.kind == "cmd" and item.target == "app:settings":
            self._open_settings()
        elif item.kind == "cmd" and ":" not in item.target:
            self._power(item.target)
        else:
            u32.AllowSetForegroundWindow(0xFFFFFFFF)        # let what we open come to the front
            app = item.kind == "app"
            self.finder.open((APPS if app else "") + item.target, "runas" if admin and app else "open")
            self.close_menu()

    def _open_settings(self):
        self.close_menu()
        if self.settings_callback:
            self.settings_callback()

    def _power(self, name: str):
        if name in CONFIRM and self._armed != name:         # these can lose unsaved work: ask once more
            self._armed = name
            self._disarm.start(4000)
            self.update()
            return
        self.close_menu()
        QTimer.singleShot(150, lambda: run_command(name))

    def _clear_armed(self):
        self._armed = None
        self.update()

    def _context(self, item: Item, pos):
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        menu.addAction("Open", lambda: self._run(item))
        if item.kind == "app":
            pins, name = self._pins, item.title.lower()
            others = [p for p in pins if p != name]
            if name in pins:
                menu.addAction("Unpin", lambda: self._set_pins(others))
                if pins[0] != name:
                    menu.addAction("Move to the front", lambda: self._set_pins([name] + others))
            else:
                menu.addAction("Pin", lambda: self._set_pins(pins + [name]))
            menu.addAction("Run as administrator", lambda: self._run(item, admin=True))
        if os.path.isabs(item.target) and os.path.exists(item.target):
            menu.addAction("Open file location", lambda: self._show_file(item.target))
        self._menu_open = True
        try:
            menu.exec(pos)
        finally:
            self._menu_open = False
            menu.deleteLater()
            QTimer.singleShot(0, self._maybe_close)

    def _set_pins(self, pins: list[str]):
        self.cfg.set("search_pins", pins)
        self._sort_apps()
        self._rebuild()

    def _show_file(self, path: str):
        u32.AllowSetForegroundWindow(0xFFFFFFFF)
        subprocess.Popen(f'explorer.exe /select,"{path}"')
        self.close_menu()

    # ---- keyboard ---- #
    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.Type.KeyPress and self._key(e):
            return True
        return super().eventFilter(obj, e)

    def _key(self, e) -> bool:
        k, mods, K, M = e.key(), e.modifiers(), Qt.Key, Qt.KeyboardModifier
        if k == K.Key_Escape:
            self.close_menu()
        elif k in (K.Key_Return, K.Key_Enter):
            if not e.isAutoRepeat():                         # holding Enter must not confirm a shutdown
                self._run(self._current(), bool(mods & M.ControlModifier and mods & M.ShiftModifier))
        elif k in (K.Key_Down, K.Key_Tab):
            self._move(1)
        elif k in (K.Key_Up, K.Key_Backtab):
            self._move(-1)
        elif k in (K.Key_PageDown, K.Key_PageUp):
            self._move(8 if k == K.Key_PageDown else -8)
        else:
            return False
        return True

    def _move(self, step: int):
        if not self._rows:
            return
        i = self._sel = max(0, min(len(self._rows) - 1, self._sel + step))
        self._armed = None
        top = self._ys[i] - (HEAD_H if i in self._heads else 0)       # keep it in view, with its section's name
        self._scroll = max(0.0, min(max(self._scroll, self._ys[i] + ROW_H - self._list_rect().height()), top))
        self.update()

    # ---- mouse ---- #
    def _hit(self, pos):
        return next((key for key, r in reversed(self._hits) if r.contains(pos)), None)

    def mouseMoveEvent(self, e):
        hit = self._hit(e.position())
        row = isinstance(hit, int)
        sel, button = (hit if row else self._sel), (None if row else hit)
        self.setCursor(Qt.CursorShape.ArrowCursor if hit is None else Qt.CursorShape.PointingHandCursor)
        if sel != self._sel or button != self._hover:
            self._sel, self._hover = sel, button
            self.update()

    def leaveEvent(self, e):
        if self._hover is not None:
            self._hover = None
            self.update()

    def mousePressEvent(self, e):
        hit, left = self._hit(e.position()), e.button() == Qt.MouseButton.LeftButton
        if isinstance(hit, int):
            self._sel = hit
            item = self._current()
            if left:
                self._run(item)
            elif e.button() == Qt.MouseButton.RightButton and item is not None and item.kind in ("app", "file"):
                self._context(item, e.globalPosition().toPoint())
        elif not left or hit is None:
            return
        elif hit == "all":
            self._all, self._sel, self._scroll = not self._all, 0, 0.0
            self._rebuild()
        elif hit == "clear":
            self.edit.clear()
        elif hit == "user":
            self._open_settings()
        else:
            self._power(hit)
        self.edit.setFocus()

    def wheelEvent(self, e):
        most = max(0.0, self._total - self._list_rect().height())
        self._scroll = max(0.0, min(most, self._scroll - e.angleDelta().y() / 120 * ROW_H * 1.5))
        self.update()

    # ---- painting ---- #
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._hits = []
        self._accent = QColor(self.state.colors[0])
        full = QRectF(0, 0, W, H)
        shape = QPainterPath()
        shape.addRoundedRect(full.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        bg = QColor(self.state.island_bg())
        if glass.frosted(self.cfg):
            bg.setAlphaF(glass.OPEN_TINT)
            p.fillPath(shape, bg)
            glass.fill_gaps(p, shape, self._bands(), self.devicePixelRatioF(), bg, glass.OPEN_TINT)
            glass.sheen(p, shape, full, 0.7)
            p.setPen(glass.rim_pen(full))
        else:
            bg.setAlphaF(0.97)
            p.fillPath(shape, bg)
            p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)
        self._paint_search(p)
        self._paint_list(p)
        self._paint_footer(p)

    @staticmethod
    def _box(p, r: QRectF, rad: float, alpha: int, color=None):
        c = QColor(color or QColor(255, 255, 255))
        c.setAlpha(alpha)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(r, rad, rad)

    @staticmethod
    def _text(p, r: QRectF, text: str, font: QFont, color, align=Qt.AlignmentFlag.AlignLeft):
        p.setFont(font)
        p.setPen(color)
        p.drawText(r, align | Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, r.width()))

    @staticmethod
    def _glyph(p, r: QRectF, glyph: str, size: float, color):
        p.setFont(T.icon_font(size))
        p.setPen(color)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, glyph)

    def _edge(self, p, r: QRectF, rad: float, alpha: float):
        edge = QColor(self._accent)
        edge.setAlphaF(alpha)
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)

    def _select(self, p, r: QRectF, on: bool, rad: float = 10):
        if on:
            self._box(p, r, rad, 30)
            self._edge(p, r, rad, 0.45)

    def _icon(self, p, r: QRectF, item: Item):
        if item.glyph:
            self._box(p, r, r.width() * 0.28, 44, self._accent)
            self._glyph(p, r, item.glyph, r.width() * 0.4, T.TEXT)
            return
        pm = self._icons.get(item.icon_key)
        if pm is None:
            self.finder.want_icon(item.icon_key)
            self._box(p, r, r.width() * 0.28, 16)
            return
        s = min(r.width() / pm.width(), r.height() / pm.height())         # thumbnails aren't square
        w, h = pm.width() * s, pm.height() * s
        p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))

    def _button(self, p, key: str, r: QRectF, glyph: str, size: float, warn: bool = False):
        hover = self._hover == key
        if warn:
            self._box(p, r, r.height() / 2, 210, QColor("#FF5A5F"))
        elif hover:
            self._box(p, r, r.height() / 2, 34)
        self._glyph(p, r, glyph, size, T.TEXT if warn or hover else T.TEXT_DIM)
        self._hits.append((key, r))

    def _heading(self, p, y: float, text: str, button: str = "", glyph: str = "", right: bool = True):
        f = T.ui_font(9, QFont.Weight.DemiBold)
        self._text(p, QRectF(PAD + 6, y, 200, 22), text, f, T.TEXT_DIM)
        if button:
            w = QFontMetricsF(f).horizontalAdvance(button) + 36
            r = QRectF(W - PAD - w, y, w, 22)
            self._box(p, r, 11, 40 if self._hover == "all" else 18)
            self._text(p, QRectF(r.left() + (11 if right else 23), r.top(), w - 30, 22), button, f, T.TEXT)
            self._glyph(p, QRectF(r.right() - 22 if right else r.left() + 5, r.top(), 16, 22), glyph, 6.5, T.TEXT_DIM)
            self._hits.append(("all", r))

    def _paint_search(self, p):
        r = QRectF(PAD, PAD, W - 2 * PAD, SEARCH_H)
        self._box(p, r, 13, 22)
        self._edge(p, r, 13, 0.55)
        self._glyph(p, QRectF(r.left() + 4, r.top(), 32, r.height()), G_SEARCH, 10.5, T.TEXT_DIM)
        if self.edit.text():
            self._button(p, "clear", QRectF(r.right() - 33, r.center().y() - 13, 26, 26), G_CLEAR, 8)

    def _paint_list(self, p):
        box = self._list_rect()
        if not self._typing():                               # the section you're looking at
            here = [name for i, name in self._heads.items() if not i or self._ys[i] - HEAD_H / 2 <= self._scroll]
            name = here[-1] if here else ""
            if self._all:
                self._heading(p, TOP, f"All apps  ·  {name}", "Back", G_LEFT, right=False)
            else:
                self._heading(p, TOP, name, "All apps", G_RIGHT)
        if not self._rows:
            self._text(p, QRectF(PAD, TOP + 120, W - 2 * PAD, 30), "Getting your apps…", T.ui_font(10),
                       T.TEXT_FAINT, Qt.AlignmentFlag.AlignHCenter)
            return
        p.save()
        p.setClipRect(box)
        for i in range(max(0, bisect_right(self._ys, self._scroll) - 1), len(self._rows)):
            y = box.top() + self._ys[i] - self._scroll
            if y - HEAD_H > box.bottom():
                break
            if i and i in self._heads:
                self._text(p, QRectF(PAD + 6, y - HEAD_H + 5, 300, 22), self._heads[i],
                           T.ui_font(9, QFont.Weight.DemiBold), T.TEXT_DIM)
            self._paint_row(p, i, QRectF(box.left(), y, box.width(), ROW_H - 2), box)
        p.restore()
        if self._total > box.height() + 1:                   # where you are in a long list
            h = max(30.0, box.height() ** 2 / self._total)
            y = box.top() + (box.height() - h) * self._scroll / (self._total - box.height())
            self._box(p, QRectF(W - 10, y, 3, h), 1.5, 60)

    def _paint_row(self, p, i: int, r: QRectF, box: QRectF):
        it, on = self._rows[i], i == self._sel
        self._select(p, r, on)
        self._icon(p, QRectF(r.left() + 9, r.center().y() - 12, 24, 24), it)
        armed = it.kind == "cmd" and self._armed == it.target
        hint = "Again to confirm" if armed else "Enter  ↵" if on else KINDS[it.kind] if self._typing() else ""
        f = T.ui_font(8.5)
        hw = QFontMetricsF(f).horizontalAdvance(hint) + 4
        self._text(p, QRectF(r.right() - hw - 14, r.top(), hw, r.height()), hint, f,
                   QColor("#FF8A8E") if armed else T.TEXT_DIM if on else T.TEXT_FAINT, Qt.AlignmentFlag.AlignRight)
        x, w = r.left() + 43, r.width() - 43 - hw - 24
        best = i == 0 and self._typing()
        title = T.ui_font(11 if it.kind == "calc" else 9.5, QFont.Weight.DemiBold if best else QFont.Weight.Normal)
        if it.sub:
            self._text(p, QRectF(x, r.top() + 2, w, 19), it.title, title, T.TEXT)
            self._text(p, QRectF(x, r.top() + 19, w, 14), it.sub, T.ui_font(7.5), T.TEXT_FAINT)
        else:
            self._text(p, QRectF(x, r.top(), w, r.height()), it.title, title, T.TEXT)
        self._hits.append((i, r.intersected(box)))

    def _paint_footer(self, p):
        y = H - FOOT_H
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.drawLine(PAD, y, W - PAD, y)
        mid = y + FOOT_H / 2
        # you
        name = (self.cfg.get("user_name") or "").strip() or os.environ.get("USERNAME", "")
        f = T.ui_font(9.5, QFont.Weight.DemiBold)
        r = QRectF(PAD, mid - 17, min(220.0, QFontMetricsF(f).horizontalAdvance(name) + 54), 34)
        if self._hover == "user":
            self._box(p, r, 17, 30)
        pm = self._picture()
        ic = QRectF(r.left() + 5, mid - 12, 24, 24)
        if pm is not None:
            p.drawPixmap(ic.topLeft(), pm)
        else:
            self._box(p, ic, 12, 60, self._accent)
            self._glyph(p, ic, G_USER, 8.5, T.TEXT)
        self._text(p, QRectF(r.left() + 38, r.top(), r.width() - 46, r.height()), name, f, T.TEXT)
        self._hits.append(("user", r))
        # power
        x = W - PAD - 34
        for key, glyph, _ in reversed(POWER):
            self._button(p, key, QRectF(x, mid - 17, 34, 34), glyph, 10.5, warn=self._armed == key)
            x -= 38
        if self._armed in CONFIRM:
            hint = f"Again to {CONFIRM[self._armed]}"
        elif self._hover == "user":
            hint = "Re Dynamic settings"
        else:
            hint = next((label for k, _, label in POWER if k == self._hover), "")
        if hint:
            self._text(p, QRectF(x - 180, mid - 17, 206, 34), hint, T.ui_font(9),
                       QColor("#FF8A8E") if self._armed else T.TEXT_DIM, Qt.AlignmentFlag.AlignRight)

    def _picture(self) -> QPixmap | None:
        path = self.cfg.get("sidebar_avatar") or ""
        if self._avatar[0] != path:
            img = QImage(path) if path else QImage()
            self._avatar = (path, None if img.isNull() else T.rounded_pixmap(img, 24, 12, self.devicePixelRatioF()))
        return self._avatar[1]

    def shutdown(self):
        self._watch.stop()
        if self._catcher is not None:
            self._catcher.terminate()
            self._catcher = None
        self.close_menu()
        if self._backdrop is not None:
            self._backdrop.destroy()
        self.finder.stop()
