"""What the search menu can find: installed apps, files (Windows' own index),
Windows settings pages, sums, and a few commands.

Everything happens on this PC. A web search only opens your browser, and only
when you pick that row.
"""
from __future__ import annotations

import ast
import codecs
import ctypes
import logging
import operator
import os
import queue
import re
import struct
import threading
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

log = logging.getLogger("personal_ui")

APPS = "shell:AppsFolder\\"
PINNED_DIR = Path(os.path.expandvars(r"%APPDATA%\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"))
RECENT_DIR = Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Recent"))
START_DIRS = [Path(os.path.expandvars(p)) for p in (
    r"%APPDATA%\Microsoft\Windows\Start Menu\Programs",
    r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs")]
ENGINES = {"google": ("Google", "https://www.google.com/search?q="),
           "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q="),
           "bing": ("Bing", "https://www.bing.com/search?q=")}


@dataclass(frozen=True)
class Item:
    kind: str                 # app | file | setting | calc | web | cmd
    title: str
    target: str               # what to open (or the command's name, or the sum's answer)
    sub: str = ""
    glyph: str = ""           # an icon-font glyph, for items without an icon of their own
    words: str = ""           # extra words it's found by

    @property
    def icon_key(self) -> str:
        return "" if self.glyph else (APPS + self.target if self.kind == "app" else self.target)


# ---- Windows settings pages: name, address, glyph, extra words ---- #
_PAGES = (
    ("Display", "display", "", "screen resolution brightness scale monitor refresh"),
    ("Night light", "nightlight", "", "blue warm screen"),
    ("Sound", "sound", "", "audio volume speaker microphone output input"),
    ("Volume mixer", "apps-volume", "", "audio sound app volume"),
    ("Notifications", "notifications", "", "do not disturb focus alerts"),
    ("Power & battery", "powersleep", "", "sleep battery saver energy"),
    ("Storage", "storagesense", "", "disk space clean cleanup"),
    ("Multitasking", "multitasking", "", "snap windows desktops alt tab"),
    ("Clipboard", "clipboard", "", "copy paste history"),
    ("About this PC", "about", "", "system specs rename ram processor version"),
    ("Bluetooth & devices", "bluetooth", "", "pair headphones controller"),
    ("Printers & scanners", "printers", "", "print scan epson"),
    ("Mouse", "mousetouchpad", "", "pointer speed scroll"),
    ("Touchpad", "devices-touchpad", "", "gestures trackpad"),
    ("Wi-Fi", "network-wifi", "", "wireless internet network wifi"),
    ("Network & internet", "network-status", "", "ethernet internet connection"),
    ("VPN", "network-vpn", "", "private network"),
    ("Mobile hotspot", "network-mobilehotspot", "", "share internet tethering"),
    ("Proxy", "network-proxy", "", "network"),
    ("Background", "personalization-background", "", "wallpaper desktop picture"),
    ("Colors", "colors", "", "accent dark mode light theme"),
    ("Themes", "themes", "", "personalize cursor"),
    ("Lock screen", "lockscreen", "", "picture sign in"),
    ("Taskbar", "taskbar", "", "tray icons alignment"),
    ("Fonts", "fonts", "", "typeface install"),
    ("Installed apps", "appsfeatures", "", "uninstall remove programs add"),
    ("Default apps", "defaultapps", "", "browser open with"),
    ("Startup apps", "startupapps", "", "start with windows boot login"),
    ("Your account", "yourinfo", "", "user profile picture"),
    ("Sign-in options", "signinoptions", "", "password pin fingerprint hello"),
    ("Date & time", "dateandtime", "", "clock timezone"),
    ("Language & region", "regionlanguage", "", "keyboard layout input bahasa"),
    ("Typing", "typing", "", "keyboard autocorrect"),
    ("Game Mode", "gaming-gamemode", "", "gaming performance"),
    ("Captures", "gaming-gamedvr", "", "record screen game bar clips"),
    ("Accessibility", "easeofaccess", "", "ease access text size contrast"),
    ("Privacy & security", "privacy", "", "permissions camera location"),
    ("Windows Security", "windowsdefender", "", "antivirus virus defender firewall"),
    ("Windows Update", "windowsupdate", "", "updates upgrade check"),
    ("Recovery", "recovery", "", "reset pc restore"),
    ("Searching Windows", "cortana-windowssearch", "", "index file search folders"),
)
SETTINGS = [Item("setting", n, "ms-settings:" + p, "Windows settings", g, w) for n, p, g, w in _PAGES]
COMMANDS = [
    Item("cmd", "Lock", "lock", "Lock this PC", "", "screen"),
    Item("cmd", "Sleep", "sleep", "Put this PC to sleep", "", "suspend"),
    Item("cmd", "Restart", "restart", "Restart this PC", "", "reboot"),
    Item("cmd", "Shut down", "shutdown", "Turn this PC off", "", "shutdown power off"),
    Item("cmd", "Sign out", "signout", "Sign out of Windows", "", "log off logout"),
    Item("cmd", "Windows Settings", "ms-settings:", "", "", "preferences control"),
    Item("cmd", "Recycle Bin", "shell:RecycleBinFolder", "Open it", "", "trash deleted"),
    Item("cmd", "Downloads", "shell:Downloads", "Folder", "", "folder"),
    Item("cmd", "Documents", "shell:Personal", "Folder", "", "folder my"),
    Item("cmd", "Pictures", "shell:My Pictures", "Folder", "", "folder photos"),
    Item("cmd", "Search menu settings", "app:settings", "Re Dynamic", "", "re dynamic island options"),
]

# apps nobody types a name for on purpose: shown last
_MINOR = re.compile(r"\b(uninstall|readme|manuals?|documentation|docs|help|faqs?|release notes|website|"
                    r"reset|safe mode|module|license|import|export|migrate|support|command prompt for)\b", re.I)


# ---------------------------------------------------------------- matching --- #
def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def match(query: str, item: Item) -> float:
    """0 = no match. Whole-name starts beat word starts, initials, then anything inside."""
    q, name = " ".join(query.lower().split()), item.title.lower()
    if not q:
        return 0.0
    words = _words(name)
    if name == q:
        s = 100.0
    elif name.startswith(q):
        s = 90.0
    elif all(any(w.startswith(t) for w in words) for t in _words(q)) and _words(q):
        s = 78.0
    elif len(q) >= 2 and "".join(w[0] for w in words).startswith(q.replace(" ", "")):
        s = 66.0                                              # "vsc" -> Visual Studio Code
    elif len(q) >= 2 and q in name:
        s = 55.0
    elif len(q) >= 2 and q.replace(" ", "") in name.replace(" ", ""):
        s = 50.0                                              # "filezila" no, "file zilla" yes
    elif item.words and len(q) >= 3 and all(
            any(w.startswith(t) for w in words + item.words.split()) for t in _words(q)):
        s = 45.0
    elif len(q) >= 4 and _typo(q, words):
        s = 35.0
    else:
        return 0.0
    if item.kind == "app" and _MINOR.search(name) and not _MINOR.search(q):
        s -= 30
    return s - min(6.0, len(name) / 12)


def _typo(q: str, words: list[str]) -> bool:
    """One slip of the finger: a swapped, missing, extra or wrong letter."""
    def near(a, b):
        if abs(len(a) - len(b)) > 1 or a[:1] != b[:1]:         # ("word" is not "sword")
            return False
        i = 0
        while i < min(len(a), len(b)) and a[i] == b[i]:
            i += 1
        ra, rb = a[i:], b[i:]
        return (ra[1:] == rb[1:] or ra[1:] == rb or ra == rb[1:]
                or (len(ra) > 1 and len(rb) > 1 and ra[0] == rb[1] and ra[1] == rb[0] and ra[2:] == rb[2:]))
    return any(near(q, w) or (len(w) > len(q) and (near(q, w[:len(q)]) or near(q, w[:len(q) + 1])))
               for w in words)


# -------------------------------------------------------------- calculator --- #
_DATE = re.compile(r"\d{4}([-/.])\d{1,2}\1\d{1,2}|\d{1,2}([-/.])\d{1,2}\2(?:\d{4}|\d{2})")
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculate(text: str) -> str | None:
    """'12*(3+4)', '15% of 240', '200+10%', '2^10' -> the answer, or None when it isn't a sum."""
    s = text.strip().rstrip("=").strip().lower()
    if len(s) > 80 or not re.fullmatch(r"[\d\s.,+\-*/%^()x×÷of]+", s) or not re.search(r"\d", s) or _DATE.fullmatch(s):
        return None
    s = re.sub(r"(\d(?:[\d.]*))\s*%\s*of\s+", r"\1/100*", s)
    s = re.sub(r"(?<=[\d)])\s*[x×]\s*(?=[\d(\-.])", "*", s)
    s = re.sub(r"^(.*[\d)])\s*([+\-])\s*(\d[\d.]*)\s*%$", r"(\1)*(1\2\3/100)", s)   # 200+10% = 220, as on a calculator
    s = re.sub(r"(\d(?:[\d.]*))\s*%(?!\s*[\d(.])", r"(\1/100)", s)
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s).replace("÷", "/").replace("^", "**")
    if re.search(r"[a-z,]", s):
        return None

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 200 or abs(a) > 1e6):
                raise ValueError("too big")
            return _OPS[type(n.op)](a, b)
        raise ValueError("not a sum")

    try:
        tree = ast.parse(s.strip(), mode="eval")
        if not any(isinstance(n, ast.BinOp) for n in ast.walk(tree)):
            return None                                       # just a number
        v = ev(tree)
        if isinstance(v, complex):
            return None
        if isinstance(v, int) or (abs(v) < 1e15 and v == int(v)):
            v = int(v)
            return f"{v:,}" if abs(v) < 10 ** 18 else f"{v:.6e}"
        return f"{v:,.10g}"
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError, TypeError, MemoryError, RecursionError):
        return None


_URL = re.compile(r"(https?://\S+|(?:[\w-]+\.)+(?:com|org|net|io|dev|id|co|ai|gg|tv|me|app|edu|gov|info|xyz)"
                  r"(?:[/?#:]\S*)?)", re.I)


def results(query: str, apps, usage: dict, files=(), engine: str = "google", room: int = 10) -> list[Item]:
    """The rows for a search, best first."""
    q = query.strip()
    if not q:
        return []
    out: list[Item] = []
    answer = calculate(q)
    if answer:
        out.append(Item("calc", answer, answer, f"{q.rstrip('= ')}  ·  Enter copies it", ""))
    if _URL.fullmatch(q):
        out.append(Item("web", q, q if "://" in q else "https://" + q, "Open this website", ""))
    elif re.match(r"[a-z]:[\\/]", q, re.I) and os.path.exists(q):
        out.append(Item("file", os.path.basename(q.rstrip("\\/")) or q, os.path.normpath(q), "Open this path"))

    ranked = []
    for pool, bonus in ((apps, 4.0), (SETTINGS, 0.0), (COMMANDS, 1.0)):
        for it in pool:
            s = match(q, it)
            if s > 0:
                if it.kind == "app":
                    s += min(22.0, 5.0 * usage.get(it.target.lower(), 0) ** 0.4)
                ranked.append((s + bonus, it))
    ranked.sort(key=lambda e: (-e[0], e[1].title.lower()))
    found = [it for _, it in ranked]
    files = list(files)
    name, address = ENGINES.get(engine, ENGINES["google"])
    web = Item("web", f"Search the web for “{q}”", address + quote_plus(q), name, "")
    left = room - len(out) - 1
    keep = min(len(files), max(left - len(found), 4))         # files always get a few rows
    out += found[:left - keep] + files[:keep] + [web]
    return out


# ------------------------------------------------------------ what's on this PC --- #
def read_usage() -> dict[str, int]:
    """How often each app was started, from Windows' own counters (what the Start
    menu's "most used" list comes from)."""
    out: dict[str, int] = {}
    root = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist\{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}\Count"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, data, _ = winreg.EnumValue(k, i)
                if isinstance(data, bytes) and len(data) >= 8:
                    n = struct.unpack_from("<I", data, 4)[0]
                    if 0 < n < 1_000_000:
                        out[codecs.decode(name, "rot13").lower()] = n
    except OSError:
        pass
    return out


_FOLDERS = {"{6d809377-6af0-444b-8957-a3773f02200e}": "%ProgramW6432%",
            "{7c5a40ef-a0fb-4bfc-874a-c0f2e0b9fa8e}": "%ProgramFiles(x86)%",
            "{1ac14e77-02e7-4e5d-b744-2eb1ae5198b7}": r"%SystemRoot%\System32",
            "{d65231b0-b2f1-4857-a4ce-a8e7c6ea7d27}": r"%SystemRoot%\SysWOW64",
            "{f38bf404-1d43-42f2-9305-67de0b28fc23}": "%SystemRoot%"}


def _gone(path: str) -> bool:
    """A leftover shortcut: its program was removed."""
    root, _, rest = path.partition("\\")
    root = _FOLDERS.get(root.lower(), root)
    full = os.path.expandvars(root) + "\\" + rest
    return bool(re.match(r"[a-z]:\\", full, re.I)) and not os.path.exists(full)


def list_apps(shell) -> list[Item]:
    items = shell.NameSpace("shell:AppsFolder").Items()
    best: dict[str, Item] = {}
    for n in range(items.Count):
        it = items.Item(n)
        name, path = it.Name, it.Path
        if not name or not path or path.lower().startswith(("http:", "https:")):
            continue
        key = name.lower()
        # the same game twice (its .exe and its Steam link): the Steam one starts it properly
        if key in best and not path.lower().startswith("steam:"):
            continue
        if not _gone(path):
            best[key] = Item("app", name, path)
    return sorted(best.values(), key=lambda a: a.title.lower())


def taskbar_pins() -> list[str]:
    """Names of the apps pinned to the taskbar, for the first time the menu opens."""
    try:
        return [p.stem.lower() for p in sorted(PINNED_DIR.glob("*.lnk"), key=lambda p: p.stat().st_mtime)]
    except OSError:
        return []


def _start_stamp() -> tuple:
    """Changes when a shortcut is added to or removed from the Start menu folders."""
    out = []
    for root in START_DIRS:
        for d, _, _ in os.walk(root):
            try:
                out.append(os.stat(d).st_mtime_ns)
            except OSError:
                pass
    return tuple(out)


# ------------------------------------------------------------------- icons --- #
class _GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
                ("used", wintypes.DWORD), ("important", wintypes.DWORD), ("colors", wintypes.DWORD * 4)]


_s32 = ctypes.WinDLL("shell32")
_g32 = ctypes.WinDLL("gdi32")
_u32 = ctypes.WinDLL("user32")
_s32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID),
                                             ctypes.POINTER(ctypes.c_void_p)]
_s32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                               wintypes.LPCWSTR, ctypes.c_int]
_s32.ShellExecuteW.restype = ctypes.c_ssize_t
_g32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                           ctypes.c_void_p, wintypes.UINT]
_g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_u32.GetDC.argtypes = [wintypes.HWND]
_u32.GetDC.restype = wintypes.HDC
_u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_IID_FACTORY = _GUID(0xBCC18B79, 0xBA16, 0x442F, (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B))
_PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".mp4", ".mkv", ".mov")


def _method(obj, index, restype, *types):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *types)(table[index])


def shell_icon(path: str, size: int = 64) -> QImage | None:
    """The icon Windows shows for an app or file (pictures and videos: a thumbnail)."""
    obj, hbmp = ctypes.c_void_p(), wintypes.HBITMAP()
    if _s32.SHCreateItemFromParsingName(path, None, ctypes.byref(_IID_FACTORY), ctypes.byref(obj)) < 0 or not obj:
        return None
    try:
        flags = 0 if path.lower().endswith(_PICTURES) else 4                   # SIIGBF_ICONONLY
        get = _method(obj, 3, ctypes.c_long, wintypes.SIZE, ctypes.c_int, ctypes.POINTER(wintypes.HBITMAP))
        if get(obj, wintypes.SIZE(size, size), flags, ctypes.byref(hbmp)) < 0 or not hbmp:
            return None
    finally:
        _method(obj, 2, ctypes.c_ulong)(obj)                                   # Release
    dc = _u32.GetDC(None)
    try:
        bi = _BITMAPINFOHEADER(biSize=40)
        if not _g32.GetDIBits(dc, hbmp, 0, 0, None, ctypes.byref(bi), 0):
            return None
        wd, ht = bi.biWidth, abs(bi.biHeight)
        bi = _BITMAPINFOHEADER(biSize=40, biWidth=wd, biHeight=-ht, biPlanes=1, biBitCount=32)
        buf = ctypes.create_string_buffer(wd * ht * 4)
        if not _g32.GetDIBits(dc, hbmp, 0, ht, buf, ctypes.byref(bi), 0):
            return None
        raw = buf.raw
        alpha = raw[3::4]
        if not any(alpha):                                                     # a picture without transparency
            fmt = QImage.Format.Format_RGB32
        elif any(max(c) > a for c, a in zip(zip(raw[0::4], raw[1::4], raw[2::4]), alpha)):
            fmt = QImage.Format.Format_ARGB32                                  # most icons: plain alpha
        else:
            fmt = QImage.Format.Format_ARGB32_Premultiplied
        return QImage(raw, wd, ht, wd * 4, fmt).copy()
    finally:
        _u32.ReleaseDC(None, dc)
        _g32.DeleteObject(hbmp)


# ----------------------------------------------------------------- workers --- #
class Finder(QObject):
    """Two background threads: one talks to the shell (apps, icons, opening things),
    the other asks Windows' file index, which can take a moment."""
    apps_ready = Signal(list, dict)            # apps, how often each was started
    recent_ready = Signal(list)
    files_ready = Signal(str, list)            # the query they belong to
    icon_ready = Signal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: queue.PriorityQueue = queue.PriorityQueue()
        self._n = 0
        self._want_files = ""
        self._files_event = threading.Event()
        self._asked: set[str] = set()
        self._stop = False
        threading.Thread(target=self._shell_loop, name="search-shell", daemon=True).start()
        threading.Thread(target=self._files_loop, name="search-files", daemon=True).start()

    # ---- asked by the menu ---- #
    def _add(self, priority: int, *job):
        self._n += 1
        self._jobs.put((priority, self._n, job))

    def refresh(self):
        self._add(1, "apps")
        self._add(1, "recent")

    def want_icon(self, key: str):
        if key and key not in self._asked:
            self._asked.add(key)
            self._add(2, "icon", key)

    def forget_icons(self):
        self._asked.clear()

    def open(self, target: str, verb: str = "open"):
        self._add(0, "open", target, verb)

    def find_files(self, query: str):
        self._want_files = query
        self._files_event.set()

    def stop(self):
        self._stop = True
        self._files_event.set()
        self._add(0, "stop")

    # ---- the shell thread ---- #
    def _shell_loop(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        stamp, listed = None, 0.0
        while True:
            _, _, job = self._jobs.get()
            try:
                if job[0] == "stop":
                    return
                if job[0] == "apps":
                    now_stamp = _start_stamp()
                    if now_stamp != stamp or time.monotonic() - listed > 1800:
                        stamp, listed = now_stamp, time.monotonic()
                        self._apps = list_apps(shell)
                    self.apps_ready.emit(self._apps, read_usage())
                elif job[0] == "recent":
                    self.recent_ready.emit(self._recent())
                elif job[0] == "icon":
                    img = shell_icon(job[1])
                    if img is not None and not img.isNull():
                        self.icon_ready.emit(job[1], img)
                elif job[0] == "open":
                    self._open(shell, *job[1:])
            except Exception:
                log.exception("search: %s failed", job[0])

    @staticmethod
    def _open(shell, target: str, verb: str):
        """Start it through Explorer, the way the Start menu would: an app started
        straight from here would inherit our own environment and library paths."""
        if verb == "open":
            try:
                desktop = shell.Windows().Item(ctypes.c_uint(8))               # SWC_DESKTOP
                desktop.Document.Application.ShellExecute(target, "", "", "open", 1)
                return
            except Exception:
                log.info("search: Explorer didn't take it, opening directly", exc_info=True)
        _s32.ShellExecuteW(None, verb, target, None, None, 1)

    @staticmethod
    def _recent(limit: int = 6) -> list[Item]:
        import comtypes.client
        ws = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
        try:
            links = sorted(RECENT_DIR.glob("*.lnk"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]
        except OSError:
            return []
        out, seen = [], set()
        for lnk in links:
            try:
                path = ws.CreateShortcut(str(lnk)).TargetPath
            except Exception:
                continue
            if (not path or path.lower() in seen or path.startswith("\\\\")
                    or "\\appdata\\" in path.lower() or not os.path.isfile(path)):
                continue
            seen.add(path.lower())
            out.append(Item("file", os.path.basename(path), path, _short(os.path.dirname(path))))
            if len(out) == limit:
                break
        return out

    # ---- the file index thread ---- #
    def _files_loop(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        conn, done = None, ""
        while True:
            self._files_event.wait()
            time.sleep(0.07)                                   # let a fast typist finish the word
            self._files_event.clear()
            if self._stop:
                return
            q = self._want_files
            words = _words(q)
            if q == done or sum(map(len, words)) < 2:
                done = q
                continue
            try:
                if conn is None:
                    conn = comtypes.client.CreateObject("ADODB.Connection", dynamic=True)
                    conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
                found = self._query(conn, comtypes.client, words)
            except Exception as e:                             # indexing turned off, or still starting
                log.info("search: file index not available: %s", e)
                conn, found = None, []
            done = q
            if q == self._want_files:
                self.files_ready.emit(q, found)

    @staticmethod
    def _query(conn, client, words: list[str]) -> list[Item]:
        # words are letters and digits only (_words), so nothing can break out of the quotes
        cond = " AND ".join(f"CONTAINS(System.ItemNameDisplay, '\"{w}*\"')" for w in words[:6])
        rs = client.CreateObject("ADODB.Recordset", dynamic=True)
        rs.Open("SELECT TOP 200 System.ItemNameDisplay, System.ItemPathDisplay FROM SystemIndex "
                f"WHERE SCOPE='file:' AND {cond} ORDER BY System.DateModified DESC", conn)
        out = []
        while not rs.EOF:
            name, path = rs.Fields.Item(0).Value, rs.Fields.Item(1).Value
            rs.MoveNext()
            low = (path or "").lower()
            if not name or not path or low.endswith(".lnk") or any(d in low for d in _NOISE):
                continue
            out.append(Item("file", name, path, _short(os.path.dirname(path))))
        rs.Close()
        first = words[0]
        out.sort(key=lambda i: not i.title.lower().startswith(first))          # stable: newest first in each half
        return out[:8]


# folders full of files nobody looks for by name
_NOISE = ("\\appdata\\", "\\programdata\\", "\\node_modules\\", "\\site-packages\\", "\\__pycache__\\",
          "\\.git\\", "\\.gradle\\", "\\.venv\\", "\\.cache\\", "\\.vscode\\", "\\packagecache\\",
          "\\$recycle.bin\\")


def _short(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.lower().startswith(home.lower()) else path
