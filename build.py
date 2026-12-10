"""Build bin/Re Dynamic/Re Dynamic.exe, then drop Qt files the app never loads
(software OpenGL, translations, unused plugins): about 30 MB less to read.

Run:  .venv\Scripts\python.exe build.py
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
QT = ROOT / "bin" / "Re Dynamic" / "_internal" / "PySide6"
UNUSED = [
    "opengl32sw.dll",                       # software OpenGL: widgets don't use it
    "translations",                         # Qt's own dialogs in other languages
    "plugins/generic", "plugins/networkinformation", "plugins/tls",
    "plugins/platforms/qdirect2d.dll", "plugins/platforms/qminimal.dll",
    "plugins/platforms/qoffscreen.dll",
    "plugins/imageformats/qicns.dll", "plugins/imageformats/qtga.dll",
    "plugins/imageformats/qtiff.dll", "plugins/imageformats/qwbmp.dll",
]


def main() -> int:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
           "--name", "Re Dynamic", "--icon", str(ROOT / "assets" / "icon.ico"),
           "--distpath", "bin", "--workpath", "build", "--specpath", "build",
           "--collect-submodules", "winrt", "--collect-all", "shazamio_core",
           "--collect-all", "shazamio", "--hidden-import", "pyaudiowpatch",
           "--hidden-import", "comtypes.stream", "--exclude-module", "tkinter",
           "main.py"]
    if subprocess.call(cmd, cwd=ROOT):
        return 1
    saved = 0
    for rel in UNUSED:
        p = QT / rel
        if p.is_dir():
            saved += sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p)
        elif p.exists():
            saved += p.stat().st_size
            p.unlink()
    print(f"removed {saved / 1e6:.0f} MB of unused Qt files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
