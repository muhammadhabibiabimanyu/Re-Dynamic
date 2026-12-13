"""Real-time background blur behind the island (Windows 10/11).

Windows' compositor blur (the taskbar's "blur behind") always fills a window's
whole rectangle; it ignores window regions and per-pixel alpha. So the blur is
built from a few click-through native windows right below the island: one for
the body and thin bands that step inward along the rounded corners. The island
paints its tint on top, which hides the tiny steps. The windows' black
background is drawn as transparent by the compositor, so only blur shows.
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

ACCENT_DISABLED = 0
ACCENT_ENABLE_BLURBEHIND = 3
WCA_ACCENT_POLICY = 19

WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SW_HIDE = 0
BLACK_BRUSH = 4
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class ACCENTPOLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.POINTER(ACCENTPOLICY)),
                ("SizeOfData", ctypes.c_size_t)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


user32.SetWindowCompositionAttribute.argtypes = [wintypes.HWND, ctypes.POINTER(WINCOMPATTRDATA)]
user32.SetWindowCompositionAttribute.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.BeginDeferWindowPos.argtypes = [ctypes.c_int]
user32.BeginDeferWindowPos.restype = wintypes.HANDLE
user32.DeferWindowPos.argtypes = [wintypes.HANDLE, wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.DeferWindowPos.restype = wintypes.HANDLE
user32.EndDeferWindowPos.argtypes = [wintypes.HANDLE]
gdi32.GetStockObject.restype = wintypes.HGDIOBJ
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


@WNDPROC
def _wndproc(hwnd, msg, wp, lp):
    if msg == WM_NCHITTEST:          # never take the mouse; the island handles it
        return HTTRANSPARENT
    return user32.DefWindowProcW(hwnd, msg, wp, lp)


_CLASS = "PersonalUIBlurBackdrop"
_registered = False


def _register():
    global _registered
    if _registered:
        return
    wc = WNDCLASSW()
    wc.lpfnWndProc = _wndproc
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hbrBackground = gdi32.GetStockObject(BLACK_BRUSH)
    wc.lpszClassName = _CLASS
    user32.RegisterClassW(ctypes.byref(wc))
    _registered = True


def set_accent(hwnd: int, enabled: bool) -> bool:
    accent = ACCENTPOLICY(ACCENT_ENABLE_BLURBEHIND if enabled else ACCENT_DISABLED, 0, 0, 0)
    data = WINCOMPATTRDATA(WCA_ACCENT_POLICY, ctypes.pointer(accent), ctypes.sizeof(accent))
    return bool(user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data)))


def shape_bands(left: float, top: float, right: float, bottom: float,
                top_rad: float, bot_rad: float, dpr: float) -> list[tuple[int, int, int, int]]:
    """A rounded shape (logical px) as a body rectangle plus a few bands that
    step inward along the rounded corners, in physical px. Every band stays
    inside the shape, so the blur never spills past the edge."""

    def inset(depth: float, radius: float) -> float:
        # how far the curve is from the side, `depth` px past the corner's centre line
        d = max(0.0, min(radius, depth))
        return radius - math.sqrt(max(0.0, radius * radius - d * d))

    def px(x0, y0, x1, y1):
        X0, Y0 = math.ceil(x0 * dpr), math.ceil(y0 * dpr)
        X1, Y1 = math.floor(x1 * dpr), math.floor(y1 * dpr)
        return (X0, Y0, X1 - X0, Y1 - Y0)

    rects = [px(left, top + top_rad, right, bottom - bot_rad)]
    for radius, at_top in ((bot_rad, False), (top_rad, True)):
        if radius < 1:
            continue
        # few, tall bands: thin ones look streaky (each blurs on its own)
        if radius * dpr > 24:
            # big corners (the opened island): a few tall bands; thin ones blur badly
            # (streaks), so the outermost bit is left to the painted tint instead
            cuts = (0.0, 0.5, 0.75, 0.9)
        elif radius * dpr > 8:
            cuts = (0.0, 0.5, 0.78, 0.93, 1.0)
        else:
            cuts = (0.0, 0.6, 1.0)
        for c0, c1 in zip(cuts, cuts[1:]):
            a0, a1 = radius * c0, radius * c1          # depth into the corner
            if at_top:
                y0, y1 = top + radius - a1, top + radius - a0
            else:
                y0, y1 = bottom - radius + a0, bottom - radius + a1
            dx = inset(a1, radius)                     # the band's narrow (outer) edge
            rects.append(px(left + dx, y0, right - dx, y1))
    return rects


class _BlurWindow:
    def __init__(self, topmost: bool = True):
        _register()
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
            | (WS_EX_TOPMOST if topmost else 0),
            _CLASS, "Personal UI blur", WS_POPUP, 0, 0, 1, 1, None, None,
            kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError("could not create blur window")
        set_accent(self.hwnd, True)
        self.visible = False


class BlurBackdrop:
    """Blur shaped by a set of rectangles, kept just below `owner_hwnd`."""

    def __init__(self, topmost: bool = True):
        self.topmost = topmost
        self._pool: list[_BlurWindow] = []

    def update(self, owner_hwnd: int, rects: list[tuple[int, int, int, int]]):
        """rects: (x, y, w, h) in physical px, relative to the owner window."""
        origin = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(owner_hwnd), ctypes.byref(origin))
        rects = [r for r in rects if r[2] > 0 and r[3] > 0]
        while len(self._pool) < len(rects):
            self._pool.append(_BlurWindow(self.topmost))
        hdwp = user32.BeginDeferWindowPos(len(self._pool))
        for i, win in enumerate(self._pool):
            if i < len(rects):
                x, y, w, h = rects[i]
                flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
                hdwp = user32.DeferWindowPos(hdwp, win.hwnd, wintypes.HWND(owner_hwnd),
                                             origin.left + x, origin.top + y, w, h, flags)
                win.visible = True
            elif win.visible:
                hdwp = user32.DeferWindowPos(hdwp, win.hwnd, None, 0, 0, 0, 0,
                                             SWP_NOACTIVATE | SWP_HIDEWINDOW | SWP_NOMOVE
                                             | SWP_NOSIZE | SWP_NOZORDER)
                win.visible = False
            if not hdwp:
                break
        if hdwp:
            user32.EndDeferWindowPos(hdwp)

    def hide(self):
        for win in self._pool:
            if win.visible:
                user32.ShowWindow(win.hwnd, SW_HIDE)
                win.visible = False

    def destroy(self):
        for win in self._pool:
            user32.DestroyWindow(win.hwnd)
        self._pool.clear()
