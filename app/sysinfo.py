"""System readings for the sidebar, collected on a background thread.

Once a second: CPU, RAM, network speed, volume. Less often: disks, Wi-Fi name,
recycle bin, temperatures (Windows' thermal-zone counter for the CPU, nvidia-smi
for an NVIDIA GPU), battery. Nothing here leaves the PC.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

import psutil
from PySide6.QtCore import QThread, Signal

log = logging.getLogger("personal_ui")
NO_WINDOW = 0x08000000


# ---- one-off facts ---- #
def os_name() -> str:
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
        name = winreg.QueryValueEx(k, "ProductName")[0]
        build = int(winreg.QueryValueEx(k, "CurrentBuild")[0])
        try:
            ver = winreg.QueryValueEx(k, "DisplayVersion")[0]
        except OSError:
            ver = ""
        if build >= 22000:                       # Windows 11 still says "Windows 10" here
            name = name.replace("Windows 10", "Windows 11")
        return f"{name} {ver}".strip()
    except OSError:
        return "Windows"


def cpu_name() -> str:
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        raw = winreg.QueryValueEx(k, "ProcessorNameString")[0]
    except OSError:
        return "CPU"
    raw = re.sub(r"\(R\)|\(TM\)|CPU|Processor|\d+th Gen|@.*", "", raw)
    raw = re.sub(r"Intel\s+Core\s+", "", raw)
    return re.sub(r"\s+", " ", raw).strip() or "CPU"


def account_picture() -> Path | None:
    """Your Windows account picture (largest small copy), if there is one."""
    base = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "AccountPictures"
    best, best_size = None, 0
    try:
        for f in base.glob("*/*-Image*.jpg"):
            m = re.search(r"-Image(\d+)\.jpg$", f.name)
            size = int(m.group(1)) if m else 0
            if size <= 448 and size > best_size:
                best, best_size = f, size
    except OSError:
        pass
    return best


def local_ip() -> str | None:
    """The LAN address this PC uses (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


# ---- temperatures ---- #
class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PdhValue)]


class ThermalZones:
    """'Thermal Zone Information' performance counter (Kelvin): works without admin."""

    def __init__(self):
        self.ok = False
        try:
            self.pdh = ctypes.windll.pdh
            self.q, self.c = wintypes.HANDLE(), wintypes.HANDLE()
            if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) == 0 and \
                    self.pdh.PdhAddEnglishCounterW(self.q, r"\Thermal Zone Information(*)\Temperature",
                                                   None, ctypes.byref(self.c)) == 0:
                self.ok = True
        except Exception:
            self.ok = False

    def read(self) -> float | None:
        if not self.ok:
            return None
        pdh = self.pdh
        if pdh.PdhCollectQueryData(self.q) != 0:
            return None
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        pdh.PdhGetFormattedCounterArrayW(self.c, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return None
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(self.c, 0x200, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        temps = [items[i].FmtValue.doubleValue - 273.15 for i in range(count.value)]
        temps = [t for t in temps if 5 < t < 130]
        return max(temps) if temps else None


def nvidia_gpu() -> tuple[str, float] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--query-gpu=name,temperature.gpu", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW)
        name, temp = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")[:2]]
        return re.sub(r"NVIDIA\s+(GeForce\s+)?", "", name), float(temp)
    except Exception:
        return None


# ---- other slow readings ---- #
class _RecycleInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def recycle_bin() -> tuple[int, int]:
    q = _RecycleInfo()
    q.cbSize = ctypes.sizeof(_RecycleInfo)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(q)) == 0:
        return int(q.i64Size), int(q.i64NumItems)
    return 0, 0


def disks(limit: int = 3) -> list[dict]:
    out = []
    for p in psutil.disk_partitions(all=False):
        if "fixed" not in p.opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        label = ctypes.create_unicode_buffer(64)
        ctypes.windll.kernel32.GetVolumeInformationW(p.mountpoint, label, 64, None, None, None, None, 0)
        out.append({"drive": p.mountpoint.rstrip("\\"), "label": label.value, "percent": u.percent,
                    "used": u.used, "total": u.total})
    return out[:limit]


def connection() -> dict:
    """{"kind": "wifi"|"ethernet"|"offline", "name": ..., "signal": %}"""
    try:
        r = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                           timeout=5, creationflags=NO_WINDOW)
        ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", r.stdout, re.M)
        sig = re.search(r"^\s*Signal\s*:\s*(\d+)%", r.stdout, re.M)
        if ssid and ssid.group(1).strip():
            return {"kind": "wifi", "name": ssid.group(1).strip(),
                    "signal": int(sig.group(1)) if sig else None}
    except Exception:
        pass
    try:
        for name, st in psutil.net_if_stats().items():
            low = name.lower()
            if st.isup and ("ethernet" in low or "lan" in low) and "virtual" not in low \
                    and "vethernet" not in low and "bluetooth" not in low:
                return {"kind": "ethernet", "name": "Ethernet", "signal": None}
    except Exception:
        pass
    return {"kind": "offline", "name": "Offline", "signal": None}


class SysInfo(QThread):
    changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False
        self._vol_delta = 0.0
        self._mute_toggle = False
        self._lock = threading.Lock()
        self._wake = threading.Event()        # a volume request: answer right away
        self.active = True                    # False while the sidebar is hidden: read nothing

    def stop(self):
        self._stop = True
        self.wait(3000)

    # called from the UI thread
    def change_volume(self, delta: float):
        with self._lock:
            self._vol_delta += delta
        self._wake.set()

    def toggle_mute(self):
        with self._lock:
            self._mute_toggle = True
        self._wake.set()

    def run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            comtypes = None
        thermal = ThermalZones()
        info = {"os": os_name(), "cpu_name": cpu_name(), "cores": psutil.cpu_count(logical=False) or 0,
                "boot": psutil.boot_time()}
        psutil.cpu_percent(None)
        last_net, last_t = psutil.net_io_counters(), time.monotonic()
        slow = {}            # name -> next time
        ev, ev_at = None, 0.0
        from .audio_dev import DefaultVolume
        speakers = DefaultVolume()
        while not self._stop:
            self._wake.wait(1.0)
            self._wake.clear()
            if not self.active:
                continue
            now = time.monotonic()
            try:
                info["cpu"] = psutil.cpu_percent(None)
                vm = psutil.virtual_memory()
                info.update(ram=vm.percent, ram_used=vm.used, ram_total=vm.total)
            except Exception:
                log.debug("sysinfo fast read failed", exc_info=True)

            def due(name, every):
                if now >= slow.get(name, 0):
                    slow[name] = now + every
                    return True
                return False

            try:
                # reading the adapters takes ~30 ms: every 2 s is plenty for a rate
                if due("netio", 2):
                    net = psutil.net_io_counters()
                    dt = max(0.2, now - last_t)
                    info.update(up=(net.bytes_sent - last_net.bytes_sent) / dt,
                                down=(net.bytes_recv - last_net.bytes_recv) / dt,
                                sent=net.bytes_sent, recv=net.bytes_recv)
                    last_net, last_t = net, now
                if due("users", 60):
                    info["users"] = len(psutil.users())
            except Exception:
                log.debug("sysinfo net read failed", exc_info=True)

            try:
                if due("disks", 30):
                    info["disks"] = disks()
                if due("net", 15):
                    info["conn"] = connection()
                    info["ip"] = local_ip()
                if due("bin", 10):
                    info["bin"] = recycle_bin()
                if due("temp", 5):
                    info["cpu_temp"] = thermal.read()
                if due("gpu", 20):                  # starts nvidia-smi: not too often
                    info["gpu"] = nvidia_gpu()
                if due("battery", 10):
                    b = psutil.sensors_battery()
                    info["battery"] = (b.percent, b.power_plugged) if b else None
            except Exception:
                log.debug("sysinfo slow read failed", exc_info=True)

            # volume (and scroll / click requests from the sidebar)
            if comtypes is not None:
                try:
                    if ev is None or now - ev_at > 5:
                        ev, _ = speakers.get()
                        ev_at = now
                    if ev is not None:
                        with self._lock:
                            delta, self._vol_delta = self._vol_delta, 0.0
                            mute, self._mute_toggle = self._mute_toggle, False
                        if delta:
                            level = float(ev.GetMasterVolumeLevelScalar())
                            ev.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level + delta)), None)
                        if mute:
                            ev.SetMute(not ev.GetMute(), None)
                        info["volume"] = (float(ev.GetMasterVolumeLevelScalar()), bool(ev.GetMute()))
                except Exception:
                    ev = None
                    speakers.reset()
            self.changed.emit(dict(info))
        ev = None                                  # release COM objects before uninitializing
        speakers.reset()
        import gc
        gc.collect()
        if comtypes is not None:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
