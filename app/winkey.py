"""The Windows key (and the taskbar's Start button) open Re Dynamic's search menu.

Runs as its own small process (`Re Dynamic.exe --winkey <window> <process id>`),
with nothing but ctypes loaded. A keyboard hook makes every key press wait for its
answer, so it must never share a process with the busy app: here it replies in
microseconds, also while a game is running.

It only looks for one thing: the Windows key pressed and released on its own.
Win+E, Win+Shift+S and so on pass through untouched, and no key is ever stored.
If the app has hung or closed, the key does its normal job (Start opens), and
this process ends together with the app.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w

WM_OPEN = 0x8000 + 0x51                # WM_APP + n, posted to the search menu's window
BY_KEY, BY_BUTTON = 0, 1               # its wParam
MARK = 0x52654479                      # marks the key presses we send ourselves

VK_LWIN, VK_RWIN = 0x5B, 0x5C
VK_NONE = 0xE8                         # unassigned: does nothing, but Windows then sees a combination
MODIFIERS = (0x10, 0x11, 0x12)         # Shift, Ctrl, Alt
LLKHF_UP = 0x80
WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_TIMER = 0x0201, 0x0202, 0x0113
POLL_MS = 120
HELD_MS = 1200                         # a held key repeats at least this often (Windows' longest delay is 1 s)
REHOOK_S = 60                          # Windows drops a slow hook without telling: set it again now and then

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", w.POINT), ("mouseData", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _INPUTUNION)]


# own copies of the libraries: argtypes set here don't touch the rest of the app
u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, w.HINSTANCE, w.DWORD]
u32.SetWindowsHookExW.restype = w.HHOOK
u32.UnhookWindowsHookEx.argtypes = [w.HHOOK]
u32.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
u32.CallNextHookEx.restype = LRESULT
u32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u32.IsWindow.argtypes = [w.HWND]
u32.IsHungAppWindow.argtypes = [w.HWND]
u32.WindowFromPoint.argtypes = [w.POINT]
u32.WindowFromPoint.restype = w.HWND
u32.GetAncestor.argtypes = [w.HWND, w.UINT]
u32.GetAncestor.restype = w.HWND
u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
k32.GetModuleHandleW.argtypes = [w.LPCWSTR]
k32.GetModuleHandleW.restype = w.HMODULE
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.OpenProcess.restype = w.HANDLE
k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k32.GetTickCount.restype = w.DWORD


def _key(vk: int, up: bool) -> INPUT:
    inp = INPUT(type=1)
    ext = 0x0001 if vk in (VK_LWIN, VK_RWIN) else 0          # the Windows keys are "extended" keys
    inp.u.ki = KEYBDINPUT(vk, 0, (0x0002 if up else 0) | ext, 0, MARK)
    return inp


class KeyTap:
    """Decides when the Windows key was tapped on its own (kept apart from the hook
    itself so it can be tested)."""

    def __init__(self):
        self.down = 0                  # the Windows key being held, or 0
        self.alone = False
        self.seen = 0                  # when it last said so (ms)

    def held(self, now: int) -> bool:
        """After Win+L the release goes to the lock screen and never arrives here, so
        a key that stopped repeating isn't held any more. (The clock wraps at 32 bits.)"""
        return bool(self.down) and (now - self.seen) & 0xFFFFFFFF < HELD_MS

    def feed(self, vk: int, up: bool, modifiers: bool, now: int = 0) -> bool:
        """True: this is the release of a Windows key that was pressed on its own."""
        if vk in (VK_LWIN, VK_RWIN):
            if not up:
                held, self.seen = self.held(now), now
                if not held:           # a new press (a held key repeats)
                    self.down, self.alone = vk, not modifiers
                elif self.down != vk:
                    self.alone = False
                return False
            tap = self.down == vk and self.alone
            self.down, self.alone = 0, False
            return tap
        if not up:
            self.alone = False
        return False


class Catcher:
    def __init__(self, hwnd: int, pid: int):
        self.hwnd = hwnd
        self.parent = k32.OpenProcess(0x00100000, False, pid)            # SYNCHRONIZE
        self.tap = KeyTap()
        self.start_rect = None
        self.over_taskbar = False
        self._swallow_up = False
        self._khook = self._mhook = None
        self._hooked_at = 0.0
        self._kproc, self._mproc = HOOKPROC(self._on_key), HOOKPROC(self._on_mouse)
        self._look = threading.Event()
        threading.Thread(target=self._find_start, daemon=True).start()

    def _app_ok(self) -> bool:
        return bool(u32.IsWindow(self.hwnd)) and not u32.IsHungAppWindow(self.hwnd)

    # ---- keyboard ---- #
    def _on_key(self, code, wp, lp):
        if code == 0:
            try:
                k = KBDLLHOOKSTRUCT.from_address(lp)
                if k.dwExtraInfo != MARK:
                    up = bool(k.flags & LLKHF_UP)
                    win = k.vkCode in (VK_LWIN, VK_RWIN)
                    mods = win and not up and any(u32.GetAsyncKeyState(m) < 0 for m in MODIFIERS)
                    if self.tap.feed(k.vkCode, up, mods, k.time) and self._app_ok():
                        # Start only opens when nothing else was pressed in between: send a
                        # key that does nothing, then the release this event stood for
                        seq = (INPUT * 3)(_key(VK_NONE, False), _key(VK_NONE, True), _key(k.vkCode, True))
                        sent = u32.SendInput(3, seq, ctypes.sizeof(INPUT))
                        if sent:
                            u32.PostMessageW(self.hwnd, WM_OPEN, BY_KEY, 0)
                        if sent == 3:
                            return 1
            except Exception:
                pass
        return u32.CallNextHookEx(None, code, wp, lp)

    # ---- the Start button ---- #
    def _on_mouse(self, code, wp, lp):
        if code == 0 and wp in (WM_LBUTTONDOWN, WM_LBUTTONUP):
            try:
                if wp == WM_LBUTTONUP:
                    if self._swallow_up:
                        self._swallow_up = False
                        return 1
                else:
                    self._swallow_up = False
                    pt, r = MSLLHOOKSTRUCT.from_address(lp).pt, self.start_rect
                    if (r and r[0] <= pt.x < r[2] and r[1] <= pt.y < r[3]
                            and self._taskbar_at(pt) and self._app_ok()):
                        self._swallow_up = True
                        u32.PostMessageW(self.hwnd, WM_OPEN, BY_BUTTON, 0)
                        return 1
            except Exception:
                pass
        return u32.CallNextHookEx(None, code, wp, lp)

    @staticmethod
    def _taskbar_at(pt) -> int:
        h = u32.WindowFromPoint(pt)
        root = u32.GetAncestor(h, 2) if h else None
        if not root:
            return 0
        buf = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(root, buf, 64)
        return root if buf.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd") else 0

    def _find_start(self):
        """Where the Start button is, asked while the mouse is over the taskbar (it
        moves as apps open and close). Its own thread: asking takes ~30 ms."""
        finder = None
        while True:
            self._look.wait()
            self._look.clear()
            try:
                if finder is None:
                    finder = StartFinder()
                self.start_rect = finder.find(self._taskbar)
            except Exception:
                finder, self.start_rect = None, None

    # ---- housekeeping ---- #
    def _hook(self):
        mod = k32.GetModuleHandleW(None)
        old = self._khook
        self._khook = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kproc, mod, 0)
        if old:
            u32.UnhookWindowsHookEx(old)
        self._hooked_at = time.monotonic()

    def _tick(self) -> bool:
        if not self.parent or k32.WaitForSingleObject(self.parent, 0) == 0 or not u32.IsWindow(self.hwnd):
            return False                                                 # the app is gone
        now = time.monotonic()
        if now - self._hooked_at > REHOOK_S and not self.tap.held(k32.GetTickCount()):
            self._hook()
        pt = w.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        taskbar = self._taskbar_at(pt)
        if taskbar:
            self._taskbar = taskbar
            if not self.over_taskbar or now - self._asked > 1.0:
                self._asked = now
                self._look.set()
            if not self._mhook:          # only while the mouse is on the taskbar
                self._mhook = u32.SetWindowsHookExW(WH_MOUSE_LL, self._mproc, k32.GetModuleHandleW(None), 0)
        elif self._mhook and not self._swallow_up:
            u32.UnhookWindowsHookEx(self._mhook)
            self._mhook = None
        self.over_taskbar = bool(taskbar)
        return True

    def run(self):
        self._hook()
        u32.SetTimer(None, 0, POLL_MS, None)
        msg = w.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER and not self._tick():
                break
        for h in (self._khook, self._mhook):
            if h:
                u32.UnhookWindowsHookEx(h)


# ---- asking Windows where the Start button is (UI Automation) ---- #
class GUID(ctypes.Structure):
    _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        g = cls()
        ctypes.WinDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
        return g


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", w.WORD), ("r", w.WORD * 3), ("ptr", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


def _call(obj, index: int, types, *args):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])
    hr = fn(obj, *args)
    if hr < 0:
        raise OSError(hr)


class StartFinder:
    """`comtypes` would need its generated code, so this calls the interface directly.
    The numbers are the methods' places in IUIAutomation / IUIAutomationElement."""

    def __init__(self):
        ole, oleaut = ctypes.WinDLL("ole32"), ctypes.WinDLL("oleaut32")
        ole.CoInitializeEx(None, 0)
        self.ua = ctypes.c_void_p()
        hr = ole.CoCreateInstance(ctypes.byref(GUID.of("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")), None, 1,
                                  ctypes.byref(GUID.of("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")),
                                  ctypes.byref(self.ua))
        if hr < 0 or not self.ua:
            raise OSError(hr)
        oleaut.SysAllocString.restype = ctypes.c_void_p
        name = VARIANT(vt=8, ptr=oleaut.SysAllocString(ctypes.c_wchar_p("StartButton")))
        self.cond = ctypes.c_void_p()                                    # AutomationId == "StartButton"
        _call(self.ua, 23, [ctypes.c_int, VARIANT, ctypes.POINTER(ctypes.c_void_p)], 30011, name,
              ctypes.byref(self.cond))

    def find(self, taskbar: int):
        bar, btn = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            _call(self.ua, 6, [w.HWND, ctypes.POINTER(ctypes.c_void_p)], taskbar, ctypes.byref(bar))
            _call(bar, 5, [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], 4, self.cond,
                  ctypes.byref(btn))
            if not btn:
                return None
            r = w.RECT()
            _call(btn, 43, [ctypes.POINTER(w.RECT)], ctypes.byref(r))
            return (r.left, r.top, r.right, r.bottom) if r.right > r.left else None
        finally:
            for obj in (btn, bar):
                if obj:
                    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)       # Release


# ---- starting it ---- #
def spawn(hwnd: int, script: str) -> subprocess.Popen:
    """Start the catcher for the search menu's window (called by the app)."""
    import os
    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, script]
    return subprocess.Popen(cmd + ["--winkey", str(hwnd), str(os.getpid())],
                            creationflags=0x08000000, close_fds=True)


def main(argv) -> int:
    try:
        i = argv.index("--winkey")
        hwnd, pid = int(argv[i + 1]), int(argv[i + 2])
    except (ValueError, IndexError):
        return 2
    try:
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))     # real pixels
    except Exception:
        pass
    k32.SetPriorityClass(w.HANDLE(-1), 0x00000080)        # high: a key press must not wait behind a game
    Catcher(hwnd, pid).run()
    return 0
