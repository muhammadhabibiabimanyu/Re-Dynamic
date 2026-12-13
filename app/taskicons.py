"""Themed taskbar icons: each pinned app's own logo as a clean, solid neon glyph
in one of the sidebar's colors, so it keeps its recognizable shape.

The logo becomes one solid shape with its white / black details cut out
(Discord's face, Spotify's lines, Steam's arm, Chrome's white ring), like an
official monochrome icon; each app gets the neon nearest its main color.
The pinned shortcuts in the taskbar folder get the new .ico; their original
icon is remembered so "off" puts everything back. Apps re-pin or update their
shortcuts now and then (Chrome, Discord), so the check runs again later.

Some apps also get their Start menu and desktop shortcuts themed (EXTRA_APPS).
Spotify's desktop app still announces the old Store app's ID, so its shortcuts
get that ID too: then the taskbar links the running app and its pin to the
shortcut (and its neon icon) instead of falling back to the exe's own icon.
Microsoft Store apps have no shortcut file and keep their own icons.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import struct
import subprocess
from pathlib import Path

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QFileSystemWatcher, QIODevice, QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter

from .store import DATA_DIR

log = logging.getLogger("personal_ui")

PINNED_DIR = Path(os.path.expandvars(r"%APPDATA%\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"))
ICON_DIR = DATA_DIR / "taskbar_icons"
ORIGINALS = ICON_DIR / "originals.json"
STYLE_VERSION = 3                      # bump to redraw every icon after a style change
SIZES = (256, 64, 48, 40, 32, 24, 20, 16)

# apps themed even when not pinned: their Start menu / desktop shortcuts,
# with the app ID (AppUserModelID) the app's window uses
EXTRA_APPS = {"Spotify": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"}
EXTRA_DIRS = [Path(os.path.expandvars(p)) for p in (
    r"%APPDATA%\Microsoft\Windows\Start Menu\Programs",
    r"%USERPROFILE%\Desktop",
)]

# apps drawn with their color parts shaded instead of one flat shape
SHADED = {"Google Chrome"}

NEON = [QColor(c) for c in ("#5CE1E6", "#3DDBB0", "#FF6B8B", "#6E8BFF", "#C77DFF", "#FF9F5A")]


# ---- reading an icon ---- #
def extract_icon(location: str, size: int = 256) -> QImage | None:
    """'path,index' (as in a shortcut's IconLocation) → a QImage."""
    path, _, idx = location.rpartition(",")
    if not path:
        path, idx = location, "0"
    path = os.path.expandvars(path.strip().strip('"'))
    try:
        index = int(idx)
    except ValueError:
        index = 0
    hicon = ctypes.c_void_p()
    got = ctypes.windll.user32.PrivateExtractIconsW(path, index, size, size, ctypes.byref(hicon), None, 1, 0)
    if got < 1 or not hicon.value:
        return None
    try:
        img = QImage.fromHICON(hicon.value)
    finally:
        ctypes.windll.user32.DestroyIcon(hicon)
    return None if img.isNull() else img.convertToFormat(QImage.Format.Format_RGBA8888)


# ---- the neon restyle ---- #
def _to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = img.constBits()
    arr = np.frombuffer(ptr, np.uint8, img.sizeInBytes()).reshape(img.height(), img.bytesPerLine())
    return arr[:, :img.width() * 4].reshape(img.height(), img.width(), 4).astype(np.float32) / 255


def _from_array(arr: np.ndarray) -> QImage:
    data = np.ascontiguousarray((np.clip(arr, 0, 1) * 255).astype(np.uint8))
    h, w = data.shape[:2]
    return QImage(data.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def _hsv(rgb: np.ndarray):
    mx, mn = rgb.max(-1), rgb.min(-1)
    s = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    d = np.maximum(mx - mn, 1e-4)
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
    return h, s, mx


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Sum over a (2r+1) x (2r+1) window (axes 0 and 1)."""
    p = np.pad(a, ((r + 1, r), (r + 1, r)) + ((0, 0),) * (a.ndim - 2))
    c = p.cumsum(0).cumsum(1)
    return c[2 * r + 1:, 2 * r + 1:] - c[:-2 * r - 1, 2 * r + 1:] - c[2 * r + 1:, :-2 * r - 1] + c[:-2 * r - 1, :-2 * r - 1]


def _regions(a: np.ndarray) -> np.ndarray:
    """Each pixel's color region: clear, or a hue (12 steps), or dark/mid/light grey."""
    h, s, v = _hsv(a[..., :3])
    hue = ((h + 15) % 360 // 30).astype(int)
    lab = np.where(s > 0.3, 10 + hue, 1 + np.digitize(v, [0.35, 0.75]))
    return np.where(a[..., 3] < 0.5, 0, lab)


def _drop_specks(mask: np.ndarray, min_px: int) -> np.ndarray:
    from collections import deque
    h, w = mask.shape
    seen = np.zeros_like(mask)
    keep = np.zeros_like(mask)
    for y0, x0 in zip(*np.nonzero(mask)):
        if seen[y0, x0]:
            continue
        comp, q = [], deque([(y0, x0)])
        seen[y0, x0] = True
        while q:
            y, x = q.popleft()
            comp.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        if len(comp) >= min_px:
            ys, xs = zip(*comp)
            keep[list(ys), list(xs)] = True
    return keep


def _edges(a: np.ndarray, pad: int = 10) -> np.ndarray:
    lab = np.pad(_regions(a), pad)                  # edges at the icon's border count too
    onehot = (lab[..., None] == np.arange(23)).astype(np.float32)
    lab = _box(onehot, 3).argmax(-1)                # smooth out gradients and specks
    e = np.zeros(lab.shape, bool)
    dh, dv = lab[:, :-1] != lab[:, 1:], lab[:-1, :] != lab[1:, :]
    e[:, :-1] |= dh
    e[:, 1:] |= dh
    e[:-1, :] |= dv
    e[1:, :] |= dv
    return _drop_specks(e, int(e.shape[0] * 0.25))


def line_icon(src: QImage, color: QColor) -> QImage:
    """The logo traced as neon line art: its color regions become outlines."""
    img = src.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    e = _edges(_to_array(img)).astype(np.float32)[..., None]
    mask = _box(e, 7)[..., 0] > 0                   # ~1.5 px lines at taskbar size
    if mask.mean() > 0.3:                           # busy logos (lettering): thinner lines
        mask = _box(e, 4)[..., 0] > 0
    out = np.zeros(mask.shape + (4,), np.float32)
    out[..., :3] = (color.redF(), color.greenF(), color.blueF())
    out[..., 3] = mask
    return _from_array(out).scaled(256, 256, Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)


def _soft(mask: np.ndarray, r: int) -> np.ndarray:
    """Mask blurred over a (2r+1)² box, 0..1."""
    return _box(mask.astype(np.float32)[..., None], r)[..., 0] / (2 * r + 1) ** 2


def glyph_icon(src: QImage, color: QColor, shaded: bool = False) -> QImage:
    """The logo as one solid neon shape, its white / black details cut out.
    shaded: parts lighter or darker than the main color (Chrome's segments)
    show a little dimmer, so the logo's sections stay visible."""
    img = src.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    a = _to_array(img)
    alpha = a[..., 3]
    opaque = alpha > 0.5
    if not opaque.any():
        return line_icon(src, color)
    lum = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    _h, sat, _v = _hsv(a[..., :3])
    lab = _regions(a)
    vals, counts = np.unique(lab[opaque], return_counts=True)
    main = vals[counts.argmax()]                         # the logo's main color region
    main_lum = float(np.median(lum[lab == main]))
    neutral = sat < 0.25
    if np.median(sat[lab == main]) > 0.3:               # a colored logo: cut out white / black details
        hole = opaque & neutral & (np.abs(lum - main_lum) > 0.25)
    else:                                                # a grey / white logo: cut out the colored parts
        hole = opaque & ~neutral
    hole = _soft(hole, 2) > 0.5                          # no specks or jaggies
    fill = np.clip(_soft(opaque & ~hole, 1), 0, 1) * np.clip(alpha, 0, 1)
    if shaded:
        part = _soft(opaque & ~hole & (np.abs(lum - main_lum) > 0.12), 2) > 0.5
        fill = fill * np.where(part, 0.62, 1.0)
    out = np.zeros(a.shape, np.float32)
    out[..., :3] = (color.redF(), color.greenF(), color.blueF())
    out[..., 3] = fill
    return _from_array(out)


def pick_color(src: QImage, used: set[str]) -> QColor:
    """The neon closest to the logo's main hue, preferring ones not used yet."""
    h, s, v = _hsv(_to_array(src)[..., :3])
    sel = (s > 0.3) & (v > 0.2) & (_to_array(src)[..., 3] > 0.5)
    order = list(range(len(NEON)))
    if sel.any():
        hist = np.bincount(((h[sel] % 360) // 10).astype(int), minlength=36)
        main = hist.argmax() * 10 + 5
        def dist(c):
            d = abs(c.hsvHueF() * 360 - main)
            return min(d, 360 - d)
        order.sort(key=lambda i: dist(NEON[i]))
    for i in order:
        if NEON[i].name() not in used:
            return NEON[i]
    return NEON[order[0]]


def write_ico(img: QImage, path: Path):
    """A multi-size .ico (PNG entries, fine since Windows Vista)."""
    blobs = []
    for size in SIZES:
        im = img.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        im.save(buf, "PNG")
        blobs.append((size, bytes(ba)))
    head = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b"", b""
    for size, png in blobs:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    path.write_bytes(head + entries + data)


# ---- shortcuts ---- #
def set_app_id(path: Path, app_id: str) -> bool:
    """Give a shortcut an AppUserModelID if it has none or another. True if changed."""
    from comtypes import COMMETHOD, GUID, HRESULT, CoCreateInstance, IUnknown
    from comtypes.persist import IPersistFile
    from comtypes.shelllink import IShellLinkW, ShellLink
    from ctypes import wintypes as W

    class PKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]

    class PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r", ctypes.c_ushort * 3),
                    ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]

    class IPropertyStore(IUnknown):
        _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetCount", (["out"], ctypes.POINTER(W.DWORD))),
            COMMETHOD([], HRESULT, "GetAt", (["in"], W.DWORD), (["in"], ctypes.POINTER(PKEY))),
            COMMETHOD([], HRESULT, "GetValue", (["in"], ctypes.POINTER(PKEY)), (["in"], ctypes.POINTER(PROPVARIANT))),
            COMMETHOD([], HRESULT, "SetValue", (["in"], ctypes.POINTER(PKEY)), (["in"], ctypes.POINTER(PROPVARIANT))),
            COMMETHOD([], HRESULT, "Commit"),
        ]

    VT_LPWSTR = 31
    key = PKEY(GUID("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)     # PKEY_AppUserModel_ID
    link = CoCreateInstance(ShellLink._reg_clsid_, IShellLinkW)
    pf = link.QueryInterface(IPersistFile)
    pf.Load(str(path), 2)                                               # STGM_READWRITE
    store = link.QueryInterface(IPropertyStore)
    cur = PROPVARIANT()
    store.GetValue(ctypes.byref(key), ctypes.byref(cur))
    if cur.vt == VT_LPWSTR and cur.p and ctypes.wstring_at(cur.p) == app_id:
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(cur))
        return False
    ctypes.windll.ole32.PropVariantClear(ctypes.byref(cur))
    text = ctypes.create_unicode_buffer(app_id)
    new = PROPVARIANT(vt=VT_LPWSTR, p=ctypes.cast(text, ctypes.c_void_p).value)
    store.SetValue(ctypes.byref(key), ctypes.byref(new))
    store.Commit()
    pf.Save(str(path), True)
    return True


def _shell():
    import comtypes.client
    return comtypes.client.CreateObject("WScript.Shell", dynamic=True)


def _load_originals() -> dict:
    try:
        return json.loads(ORIGINALS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _refresh_icons():
    """Ask Windows to redraw shortcut icons (no Explorer restart needed)."""
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)        # ASSOCCHANGED
        subprocess.Popen(["ie4uinit.exe", "-show"], creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        pass


def _shortcuts() -> list[Path]:
    """The pinned shortcuts, then the extra apps' Start menu / desktop ones."""
    links = sorted(PINNED_DIR.glob("*.lnk"))
    for d in EXTRA_DIRS:
        links += [d / f"{name}.lnk" for name in EXTRA_APPS if (d / f"{name}.lnk").exists()]
    return links


def apply_all() -> list[str]:
    """Theme every pinned shortcut that isn't themed yet. Returns the changed names."""
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    originals = _load_originals()
    colors = originals.setdefault("_colors", {})    # each app keeps its neon color
    sh = _shell()
    changed = []
    for lnk in _shortcuts():
        try:
            if lnk.stem in EXTRA_APPS and set_app_id(lnk, EXTRA_APPS[lnk.stem]):
                changed.append(f"{lnk.stem} (app ID)")
            sc = sh.CreateShortcut(str(lnk))
            current = sc.IconLocation or ""
            shaded = lnk.stem in SHADED
            ico = ICON_DIR / f"{lnk.stem}{'.shaded' if shaded else ''}.v{STYLE_VERSION}.ico"
            if current.lower().startswith(str(ico).lower()):
                continue                                   # already ours
            if not current.lower().startswith(str(ICON_DIR).lower()):
                if current.strip() in ("", ",0"):
                    current = f"{sc.TargetPath},0"
                originals[lnk.name] = current              # the app's own icon (maybe new after an update)
            src = extract_icon(originals.get(lnk.name, current))
            if src is None:
                continue
            if lnk.name not in colors:
                colors[lnk.name] = pick_color(src, set(colors.values())).name()
            write_ico(glyph_icon(src, QColor(colors[lnk.name]), shaded), ico)
            sc.IconLocation = f"{ico},0"
            sc.Save()
            changed.append(lnk.stem)
        except Exception:
            log.warning("could not theme %s", lnk.name, exc_info=True)
    ORIGINALS.write_text(json.dumps(originals, indent=2), encoding="utf-8")
    tail = f".v{STYLE_VERSION}.ico"
    for old in ICON_DIR.glob("*.ico"):              # icons from an older style or the other look
        base = old.name[:-len(tail)] if old.name.endswith(tail) else None
        if base is None or base.endswith(".shaded") != (base.removesuffix(".shaded") in SHADED):
            try:
                old.unlink()
            except OSError:
                pass
    if changed:
        log.info("themed taskbar icons: %s", ", ".join(changed))
        _refresh_icons()
    return changed


def restore_all() -> list[str]:
    originals = _load_originals()
    sh = _shell()
    changed = []
    for lnk in _shortcuts():
        try:
            sc = sh.CreateShortcut(str(lnk))
            if (sc.IconLocation or "").lower().startswith(str(ICON_DIR).lower()) and lnk.name in originals:
                sc.IconLocation = originals[lnk.name]
                sc.Save()
                changed.append(lnk.stem)
        except Exception:
            log.warning("could not restore %s", lnk.name, exc_info=True)
    if changed:
        log.info("restored taskbar icons: %s", ", ".join(changed))
        _refresh_icons()
    return changed


class TaskbarIcons(QObject):
    """Keeps the pinned icons themed (or puts them back) per Settings."""

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(10 * 60 * 1000)               # apps update their shortcuts now and then
        QTimer.singleShot(5000, self.sync)
        # a newly pinned app gets its neon icon within seconds, not at the next check
        self.soon = QTimer(self, singleShot=True, interval=2000)
        self.soon.timeout.connect(self.sync)
        self.watch = QFileSystemWatcher([str(PINNED_DIR)], self)
        self.watch.directoryChanged.connect(lambda _: self.soon.start())

    def sync(self):
        try:
            if self.cfg.get("taskbar_icons", False):
                apply_all()
            else:
                restore_all()
        except Exception:
            log.warning("taskbar icons check failed", exc_info=True)
