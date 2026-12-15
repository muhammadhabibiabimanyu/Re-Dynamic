"""Settings and assignment storage (plain JSON files in ./data)."""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

def _find_root() -> Path:
    """The project folder. A packaged .exe (bin/Personal UI/) looks upward for the
    existing data folder so it keeps the same settings and assignments."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for d in (exe_dir, *list(exe_dir.parents)[:3]):
            if (d / "data" / "config.json").exists():
                return d
        return exe_dir
    return Path(__file__).resolve().parent.parent


ROOT = _find_root()
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

CONFIG_PATH = DATA_DIR / "config.json"
TASKS_PATH = DATA_DIR / "assignments.json"

DEFAULT_CONFIG = {
    # Weather: leave city empty to auto-detect from your internet connection,
    # or set e.g. "Jakarta". Units: "celsius" or "fahrenheit".
    "city": "",
    "temperature_unit": "celsius",
    "clock_24h": True,
    # Island
    "island_attached": True,        # glued to the top edge like a notch
    "island_shape": None,           # notch / float / pill (None: from island_attached)
    "island_minimize": True,        # shrink to a thin bar when not hovered
    "island_peek": True,            # briefly show the pill when the song changes
    "island_open": "click",         # hover shows the pill; "click" or "hover" opens full
    "island_hover_ms": 200,         # hover delay before expanding
    "island_eyes": True,            # little eyes on the idle island
    "volume_osd": True,             # show volume changes in the island
    "reminders": True,              # assignment reminders (24h / 3h / 1h / overdue)
    "rain_alerts": True,            # "rain likely around 15:00"
    "lyrics": True,                 # synced lyrics in the expanded view
    "focus_minutes": 25,
    # personal
    "app_name": "Re Dynamic",       # shown in the tray, Settings and the shortcuts
    "user_name": "",                # "Good morning, <name>"
    "greet": True,                  # greet me when I come back to the PC
    "greeting_lang": "en",          # "en" or "id" (Bahasa Indonesia)
    "favorite_artists": [],         # excited eyes when one of them plays
    "my_notes": [],                 # short messages that show now and then
    "notes_every": 30,
    "topbar": True,                 # see-through bar with pill chips across the top
    "search_menu": False,           # the Windows key opens our search menu instead of Start
    "search_web": "google",         # its web search: google | duckduckgo | bing
    "search_pins": None,            # app names pinned in it (None: the taskbar's pins)
    "water_on": True,               # "drink water" reminders
    "water_every": 45,              # minutes at the PC between them (you set it in the Water tab)
    "water_sound": "drop",          # played with the reminder: drop | chime | bubbles | off
    "water_cup_ml": 250,            # one click on the reminder / "Drink" logs this much
    "water_goal_ml": 2000,          # a day
    "game_summary": True,           # "Played 2h 14m" when a Steam game closes
    "song_memories": True,          # "Your 12th play this week" now and then
    "lyrics_extra": "romaji",       # Japanese lyrics: off | romaji | english | both
    "wallpaper_colors": True,       # idle island colours from your wallpaper
    "wallpaper_tint": True,         # island background tinted with the wallpaper's colour
    "island_bg": "behind",
    "show_sidebar": True,           # system sidebar on the desktop edge
    "sidebar_side": "left",
    "sidebar_style": "full",        # "full": full-height panel on the edge; "card": floating card
    "sidebar_on_top": False,        # False: on the desktop, behind your windows
    "sidebar_show_ip": False,       # False: 192.168.xx.xxx until clicked
    "sidebar_avatar": "",
    "taskbar_icons": False,         # pinned app icons recolored in the sidebar's neon palette
    "taskbar_tint": True,           # Windows' taskbar in the sidebar's color (via TranslucentTB)           # "" = your Windows account picture          # island background: behind | wallpaper | black              # minutes between notes (0 = off)
    "break_minutes": 5,
    "frosted": True,                # frosted glass look for the island and the top bar
    "island_blur": True,            # frosted-glass blur behind the island (Windows)
    "island_opacity": 70,           # % (100 = solid black, lower = more see-through)
    "show_island": True,
    "show_visualizer": True,
    "hide_in_fullscreen": True,   # hide over games / full-screen video & apps
    "visualizer_style": "taskbar",  # "taskbar" (rises from the taskbar) or "floating"
    "visualizer_on_top": False,
    "visualizer_locked": False,
    "visualizer_pos": None,       # [x, y] in logical pixels, None = default
    "visualizer_bars": 48,
    "start_with_windows": True,
    "first_run_done": False,
    # Discord music (see tray → "Discord music setup…")
    "discord_bot_token": "",                 # your own helper bot's token
    "discord_music_bots": ["Cloudy"],         # bot names to follow
    "recognize_discord_audio": True,          # Shazam fallback for other servers
}


def _read(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


class Config(dict):
    def __init__(self):
        super().__init__(DEFAULT_CONFIG)
        stored = _read(CONFIG_PATH, {})
        if isinstance(stored, dict):
            self.update({k: v for k, v in stored.items() if k in DEFAULT_CONFIG})
        if not CONFIG_PATH.exists():
            self.save()

    def save(self) -> None:
        _write(CONFIG_PATH, dict(self))

    def set(self, key, value) -> None:
        self[key] = value
        self.save()


# Reminder stages: (minutes before the deadline, label). See app/alerts.py.
STAGES = ((24 * 60, "due in 24h"), (180, "due in 3h"), (60, "due in 1h"), (0, "is overdue"))


def reached_stages(due: datetime | None, now: datetime | None = None) -> list[int]:
    """Reminder stages a deadline has already passed (so they stay quiet)."""
    if due is None:
        return []
    now = now or datetime.now()
    left = (due - now).total_seconds() / 60
    return [m for m, _ in STAGES if left <= m]


class Assignments:
    """List of {id, title, course, due (ISO str or ''), done}."""

    def __init__(self):
        data = _read(TASKS_PATH, [])
        self.items: list[dict] = data if isinstance(data, list) else []

    def save(self) -> None:
        _write(TASKS_PATH, self.items)

    def add(self, title: str, course: str, due: datetime | None) -> dict:
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": title.strip(),
            "course": course.strip(),
            "due": due.isoformat(timespec="minutes") if due else "",
            "done": False,
            "reminded": reached_stages(due),
        }
        self.items.append(item)
        self.save()
        return item

    def update(self, item_id: str, **changes) -> None:
        for it in self.items:
            if it["id"] == item_id:
                it.update(changes)
        self.save()

    def remove(self, item_id: str) -> None:
        self.items = [it for it in self.items if it["id"] != item_id]
        self.save()

    def sorted(self) -> list[dict]:
        def key(it):
            due = it.get("due") or "9999"
            return (it.get("done", False), due)
        return sorted(self.items, key=key)

    def pending(self) -> list[dict]:
        return [it for it in self.sorted() if not it.get("done")]


def parse_due(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
