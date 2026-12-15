"""Settings window (tray icon → Settings…). Every change applies instantly."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

from . import theme as T

QSS = """
QDialog, QWidget#page { background: #121214; }
QLabel { color: #F5F5F7; }
QLabel#desc { color: rgba(255,255,255,120); }
QLabel#section { color: rgba(255,255,255,150); }
QLabel#value { color: rgba(255,255,255,150); }
QFrame#card { background: rgba(255,255,255,9); border-radius: 12px; }
QFrame#sep { background: rgba(255,255,255,14); max-height: 1px; min-height: 1px; border: none; }
QLineEdit { background: rgba(255,255,255,14); color: #F5F5F7; border: 1px solid rgba(255,255,255,22);
            border-radius: 7px; padding: 5px 9px; selection-background-color: rgba(255,255,255,70); }
QLineEdit:focus { border-color: rgba(255,255,255,70); }
QPlainTextEdit { background: rgba(255,255,255,14); color: #F5F5F7; border: 1px solid rgba(255,255,255,22);
            border-radius: 7px; padding: 4px 6px; selection-background-color: rgba(255,255,255,70); }
QPlainTextEdit:focus { border-color: rgba(255,255,255,70); }
QComboBox { background: rgba(255,255,255,14); color: #F5F5F7; border: 1px solid rgba(255,255,255,22);
            border-radius: 7px; padding: 5px 10px; min-width: 110px; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView { background: #1d1d20; color: #F5F5F7; border: 1px solid rgba(255,255,255,30);
            selection-background-color: rgba(255,255,255,30); outline: 0; }
QPushButton { background: rgba(255,255,255,18); color: #F5F5F7; border: none; border-radius: 7px; padding: 6px 14px; }
QPushButton:hover { background: rgba(255,255,255,30); }
QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,30); border-radius: 2px; }
QSlider::sub-page:horizontal { background: #F5F5F7; border-radius: 2px; }
QSlider::handle:horizontal { background: #F5F5F7; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 4px 2px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,45); border-radius: 3px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


class Toggle(QAbstractButton):
    """iOS/Windows 11 style switch."""

    def __init__(self, checked: bool, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.valueChanged.connect(self._moved)
        self.toggled.connect(self._animate)

    def _moved(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on: bool):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        on = self._pos
        track = QColor.fromRgbF(0.96 * on + 0.25 * (1 - on), 0.96 * on + 0.25 * (1 - on),
                                0.97 * on + 0.27 * (1 - on))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + (r.width() - d - 6) * on
        p.setBrush(QColor(18, 18, 20) if on > 0.5 else QColor(235, 235, 240))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


class SettingsWindow(QDialog):
    def __init__(self, ui, parent=None):
        super().__init__(parent)
        self.ui = ui
        self.cfg = ui.config
        self.setWindowTitle(f"Settings · {ui.name()}")
        self.setWindowIcon(T.app_icon())
        self.setStyleSheet(QSS)
        self.setFont(T.ui_font(9.5))
        self.resize(560, 680)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("page")
        self.lay = QVBoxLayout(page)
        self.lay.setContentsMargins(22, 18, 22, 22)
        self.lay.setSpacing(8)
        scroll.setWidget(page)
        outer.addWidget(scroll)

        title = QLabel("Settings")
        title.setFont(T.ui_font(16, QFont.Weight.DemiBold, display=True))
        self.lay.addWidget(title)

        # ---------------- Personal ---------------- #
        card = self._section("Personal")
        self._line(card, "Your name", "The island greets you with it", "user_name", "e.g. Re")
        self._combo(card, "Greeting language", "", "greeting_lang",
                    [("English", "en"), ("Bahasa Indonesia", "id")])
        self._toggle(card, "Greet me", "When the app starts, and when you come back after 10+ "
                     "minutes away", "greet")
        hi = QPushButton("Say hi now")
        hi.clicked.connect(lambda: self.ui.personal.greet(force=True))
        self._row(card, "Try the greeting", "Shows it on the island right away", hi)
        self._line(card, "App name", "Shown in the tray, this window and the shortcuts", "app_name",
                   "Re Dynamic")
        self._lines(card, "Favorite artists", "One per line. The eyes get excited when they play. "
                    "You can also tap ♥ in the Lyrics tab.", "favorite_artists",
                    "SawanoHiroyuki[nZk]\nNeck Deep")
        self._lines(card, "My notes", "One per line. Shows now and then while you're at the PC.",
                    "my_notes", "Drink water\nYou've got this")
        self._slider(card, "Show a note every", "Drag to the left to turn notes off", "notes_every",
                     0, 120, 5, lambda v: "Off" if v == 0 else f"{v} min")
        self._toggle(card, "Song memories", "Now and then: \"Your 12th play this week\" or "
                     "\"You first played this on 3 Dec\"", "song_memories")
        self._toggle(card, "Gaming summary", "\"Played 2h 14m\" when a Steam game closes; the time "
                     "also goes in the Stats tab", "game_summary")
        self._toggle(card, "Colors from your wallpaper", "When nothing is playing, the island "
                     "takes its colors from your wallpaper", "wallpaper_colors")
        self._combo(card, "Island background", "Always dark enough for white text",
                    "island_bg", [("Match what's behind it", "behind"),
                                  ("Wallpaper color", "wallpaper"), ("Black", "black")])
        self._combo(card, "Japanese lyrics", "Extra line under each lyric line", "lyrics_extra",
                    [("Romaji", "romaji"), ("English", "english"), ("Romaji + English", "both"),
                     ("Off", "off")])
        water = QPushButton("Remind me now")
        water.clicked.connect(lambda: self.ui.personal.remind_water())
        self._row(card, "Water reminder", "Cup size, timer and daily goal are in the island's "
                  "Water tab", water)
        note = QPushButton("Show one now")
        note.clicked.connect(lambda: self.ui.personal.show_note())
        self._row(card, "Try a note", "Shows the next one on the island", note, last=True)

        # ---------------- Top bar ---------------- #
        card = self._section("Top bar")
        self._toggle(card, "Show the top bar", "See-through bar with small chips: your name, the app "
                     "you're using, the time, network, volume, battery. The island sits in its "
                     "middle. Click the chips for Windows' quick settings and notifications",
                     "topbar")
        self._toggle(card, "Frosted glass", "Blurs what's behind the bar's chips, the island, the "
                     "sidebar and the visualizer, with a light tint and a bright edge. Off: a solid tint",
                     "frosted", last=True)

        # ---------------- Search menu ---------------- #
        card = self._section("Search menu")
        self._toggle(card, "Open with the Windows key", "The Windows key and the Start button open a "
                     "search menu for apps, files, settings and sums instead of Start. Shortcuts like "
                     "Win+E keep working, and Ctrl+Esc still opens the normal Start", "search_menu")
        self._combo(card, "Web search", "Opens in your browser, only when you pick it", "search_web",
                    [("Google", "google"), ("DuckDuckGo", "duckduckgo"), ("Bing", "bing")], last=True)

        # ---------------- Sidebar ---------------- #
        card = self._section("Sidebar")
        self._toggle(card, "Show sidebar", "CPU, RAM, disks, network, weather and more on the "
                     "desktop edge. Win+Alt+S brings it in front for a moment", "show_sidebar")
        self._combo(card, "Side", "", "sidebar_side", [("Left", "left"), ("Right", "right")])
        self._combo(card, "Style", "Full height: a panel from the top of the screen to the bottom. "
                    "Floating: a rounded card", "sidebar_style",
                    [("Full height", "full"), ("Floating", "card")])
        self._toggle(card, "Keep on top", "Off: it sits on the desktop, behind your windows",
                     "sidebar_on_top")
        self._toggle(card, "Color the taskbar to match", "Windows' taskbar takes the sidebar's color "
                     "(uses TranslucentTB)", "taskbar_tint")
        self._toggle(card, "Themed taskbar icons", "Pinned apps' icons in the sidebar's colors. "
                     "Store apps keep theirs", "taskbar_icons")
        self._toggle(card, "Show full IP address", "Off: hidden until you click it, for screenshots",
                     "sidebar_show_ip")
        pick = QPushButton("Choose…")
        pick.clicked.connect(self._pick_avatar)
        self._row(card, "Profile picture", "Your Windows account picture unless you choose one",
                  pick, last=True)

        # ---------------- Island ---------------- #
        card = self._section("Island")
        if "island_shape" not in self.cfg:
            self.cfg["island_shape"] = "notch" if self.cfg.get("island_attached", True) else "float"
        self._combo(card, "Shape", "Notch: flush with the screen edge. Floating: a rounded pill "
                    "just below it. Pill: small, level with the top bar's chips", "island_shape",
                    [("Notch", "notch"), ("Floating", "float"), ("Pill", "pill")])
        self._toggle(card, "Minimize when not hovered",
                     "Shrinks to a thin bar until your cursor reaches the top of the screen. "
                     "Stays open while music is playing",
                     "island_minimize")
        self._toggle(card, "Show briefly when the song changes",
                     "Pops out the song name for a few seconds, then minimizes again", "island_peek")
        self._combo(card, "Open the island", "", "island_open",
                    [("On hover", "hover"), ("On click", "click")])
        self._slider(card, "Hover delay", "How long to hover before it opens", "island_hover_ms",
                     0, 800, 50, lambda v: f"{v} ms")
        self._toggle(card, "Eyes", "When nothing plays: they follow your cursor and blink",
                     "island_eyes")
        self._toggle(card, "Blur behind", "Frosted glass, like the Start menu", "island_blur")
        self._slider(card, "Opacity", "Lower = more see-through", "island_opacity",
                     50, 100, 5, lambda v: f"{v}%")
        self._toggle(card, "24-hour clock", "", "clock_24h")
        self._toggle(card, "Hide over full-screen apps", "Games, full-screen video and apps",
                     "hide_in_fullscreen")
        self._toggle(card, "Show the island", "", "show_island", last=True)

        # ---------------- Weather ---------------- #
        card = self._section("Weather")
        city = QLineEdit(self.cfg.get("city", ""))
        city.setPlaceholderText("Auto-detect")
        city.setFixedWidth(180)
        city.editingFinished.connect(lambda: self._set("city", city.text().strip()))
        self._row(card, "Location", "City name, or leave empty to detect automatically", city)
        self._combo(card, "Units", "", "temperature_unit",
                    [("Celsius (°C)", "celsius"), ("Fahrenheit (°F)", "fahrenheit")], last=True)

        # ---------------- Visualizer ---------------- #
        card = self._section("Visualizer")
        self._toggle(card, "Show the visualizer", "", "show_visualizer")
        self._combo(card, "Style", "", "visualizer_style",
                    [("Rise from the taskbar", "taskbar"), ("Glass widget", "widget"),
                     ("Both", "both")])
        self._toggle(card, "Always on top", "Otherwise it only shows on the desktop, behind windows",
                     "visualizer_on_top")
        self._toggle(card, "Lock position", "Widget: click-through; turn off to drag it",
                     "visualizer_locked")
        self._slider(card, "Number of bars", "Widget", "visualizer_bars", 16, 96, 4, str)
        reset = QPushButton("Reset")
        reset.clicked.connect(self.ui.reset_visualizer_position)
        self._row(card, "Position", "Widget: back under the date on your wallpaper", reset,
                  last=True)

        # ---------------- Notifications ---------------- #
        card = self._section("Notifications")
        self._toggle(card, "Volume", "Show volume changes in the island", "volume_osd")
        self._toggle(card, "Assignment reminders", "24 h, 3 h and 1 h before, and when overdue",
                     "reminders")
        self._toggle(card, "Rain alerts", "When rain is likely in the next few hours",
                     "rain_alerts")
        self._toggle(card, "Synced lyrics", "Current line in the open island (from LRCLIB)",
                     "lyrics", last=True)

        # ---------------- Focus timer ---------------- #
        card = self._section("Focus timer")
        self._slider(card, "Focus length", "Start it from the timer button in the island",
                     "focus_minutes", 10, 60, 5, lambda v: f"{v} min")
        self._slider(card, "Break length", "Starts on its own after a focus session",
                     "break_minutes", 3, 15, 1, lambda v: f"{v} min", last=True)

        # ---------------- General ---------------- #
        card = self._section("General")
        self._toggle(card, "Start with Windows", "", "start_with_windows")
        discord = QPushButton("Set up…")
        discord.clicked.connect(self.ui.open_discord_setup)
        self._row(card, "Discord music", "Show Cloudy's songs on the island", discord)
        data = QPushButton("Open folder")
        data.clicked.connect(self.ui.open_data_folder)
        self._row(card, "Data", "Assignments, settings and logs", data, last=True)
        self.lay.addStretch(1)


    # ---- building blocks ---- #
    def _set(self, key, value):
        self.ui.set_option(key, value)

    def _section(self, name: str) -> QVBoxLayout:
        label = QLabel(name.upper())
        label.setObjectName("section")
        label.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        self.lay.addSpacing(8)
        self.lay.addWidget(label)
        card = QFrame()
        card.setObjectName("card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(16, 6, 16, 6)
        inner.setSpacing(0)
        self.lay.addWidget(card)
        return inner

    def _row(self, card: QVBoxLayout, title: str, desc: str, control: QWidget, last=False):
        row = QHBoxLayout()
        row.setContentsMargins(0, 10, 0, 10)
        text = QVBoxLayout()
        text.setSpacing(1)
        t = QLabel(title)
        t.setFont(T.ui_font(10))
        text.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("desc")
            d.setFont(T.ui_font(8.5))
            d.setWordWrap(True)
            text.addWidget(d)
        row.addLayout(text, 1)
        row.addSpacing(12)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        card.addLayout(row)
        if not last:
            sep = QFrame()
            sep.setObjectName("sep")
            card.addWidget(sep)

    def _toggle(self, card, title, desc, key, last=False):
        tg = Toggle(bool(self.cfg.get(key)))
        tg.toggled.connect(lambda on, k=key: self._set(k, on))
        if not hasattr(self, "_toggles"):
            self._toggles = {}
        self._toggles[key] = tg
        self._row(card, title, desc, tg, last)

    def _pick_avatar(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Profile picture", "",
                                              "Images (*.png *.jpg *.jpeg *.bmp *.webp *.gif)")
        if path:
            self._set("sidebar_avatar", path)

    def _line(self, card, title, desc, key, placeholder="", last=False):
        edit = QLineEdit(self.cfg.get(key, "") or "")
        edit.setPlaceholderText(placeholder)
        edit.setFixedWidth(180)
        edit.editingFinished.connect(lambda k=key, e=edit: self._set(k, e.text().strip()))
        self._row(card, title, desc, edit, last)

    def _lines(self, card, title, desc, key, placeholder="", last=False):
        """A small multi-line box saved as a list (one item per line)."""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 10, 0, 10)
        v.setSpacing(4)
        t = QLabel(title)
        t.setFont(T.ui_font(10))
        v.addWidget(t)
        d = QLabel(desc)
        d.setObjectName("desc")
        d.setFont(T.ui_font(8.5))
        d.setWordWrap(True)
        v.addWidget(d)
        edit = QPlainTextEdit("\n".join(self.cfg.get(key) or []))
        edit.setPlaceholderText(placeholder)
        edit.setFixedHeight(74)
        v.addWidget(edit)
        save = QTimer(self)
        save.setSingleShot(True)
        save.setInterval(700)
        save.timeout.connect(lambda k=key, e=edit: self._set(
            k, [ln.strip() for ln in e.toPlainText().splitlines() if ln.strip()]))
        edit.textChanged.connect(save.start)
        if not hasattr(self, "_texts"):
            self._texts = {}
        self._texts[key] = edit
        card.addWidget(box)
        if not last:
            sep = QFrame()
            sep.setObjectName("sep")
            card.addWidget(sep)

    def _combo(self, card, title, desc, key, options, last=False):
        box = QComboBox()
        for label, value in options:
            box.addItem(label, value)
        idx = max(0, box.findData(self.cfg.get(key)))
        box.setCurrentIndex(idx)
        box.currentIndexChanged.connect(lambda i, b=box, k=key: self._set(k, b.itemData(i)))
        if not hasattr(self, "_combos"):
            self._combos = {}
        self._combos[key] = box
        self._row(card, title, desc, box, last)

    def _slider(self, card, title, desc, key, lo, hi, step, fmt, last=False):
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setPageStep(step)
        s.setFixedWidth(150)
        s.setValue(int(self.cfg.get(key)))
        val = QLabel(fmt(s.value()))
        val.setObjectName("value")
        val.setFixedWidth(52)

        def changed(v, k=key):
            v = int(round(v / step) * step)
            val.setText(fmt(v))
            self._set(k, v)
        s.valueChanged.connect(changed)
        h.addWidget(s)
        h.addWidget(val)
        self._row(card, title, desc, wrap, last)

    def sync(self, key, value):
        """Keep switches in step when the tray menu changes something."""
        edit = getattr(self, "_texts", {}).get(key)
        if edit is not None and not edit.hasFocus():
            text = "\n".join(value or [])
            if edit.toPlainText() != text:
                edit.blockSignals(True)
                edit.setPlainText(text)
                edit.blockSignals(False)
        box = getattr(self, "_combos", {}).get(key)
        if box is not None and box.currentData() != value and box.findData(value) >= 0:
            box.blockSignals(True)
            box.setCurrentIndex(box.findData(value))
            box.blockSignals(False)
        tg = getattr(self, "_toggles", {}).get(key)
        if tg is not None and tg.isChecked() != bool(value):
            tg.blockSignals(True)
            tg.setChecked(bool(value))
            tg._pos = 1.0 if value else 0.0
            tg.update()
            tg.blockSignals(False)
