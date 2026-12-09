"""Is a desktop-level widget hidden behind other windows right now?

Used to pause the visualizers while you can't see them (e.g. a maximized or
full-screen app on top). Only *real* app windows count: minimized, cloaked
(other virtual desktops, suspended Store apps), click-through overlays and
tool windows are ignored, as are the desktop and the taskbar.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
else:                                   # pragma: no cover
    user32 = dwmapi = None

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                "PersonalUIBlurBackdrop"}

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

if user32 is not None:
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID,
                                             wintypes.DWORD]


def _frame(hwnd) -> wintypes.RECT | None:
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r),
                                    ctypes.sizeof(r)) != 0:
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return r


def _counts(hwnd, own: set[int]) -> bool:
    if hwnd in own or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return False
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if ex & (WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
        return False
    cloaked = wintypes.DWORD(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    if cloaked.value:
        return False
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value not in SKIP_CLASSES


def covered(rect: tuple[int, int, int, int], own: set[int]) -> bool:
    """True if one app window fully covers `rect` (x, y, w, h in physical px).

    Only meaningful for a window kept at the bottom of the z-order (every other
    window is above it). Partly covered still counts as visible.
    """
    if user32 is None:
        return False
    x, y, w, h = rect
    found = False

    @_EnumProc
    def check(hwnd, _):
        nonlocal found
        try:
            if _counts(hwnd, own):
                r = _frame(hwnd)
                if r and r.left <= x and r.top <= y and r.right >= x + w and r.bottom >= y + h:
                    found = True
                    return False            # stop enumerating
        except Exception:
            pass
        return True

    user32.EnumWindows(check, 0)
    return found
