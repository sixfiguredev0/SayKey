"""Build dist/SayKey/SayKey.exe (one folder, starts fast) and zip it for a GitHub release.

Usage: python tools/build_exe.py
"""
from pathlib import Path
import shutil
import sys

from PIL import Image
import PyInstaller.__main__
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from saykey import __version__, ui  # noqa: E402


def make_ico(path):
    app = QApplication.instance() or QApplication([])
    png = path.with_suffix(".png")
    ui.make_icon(ui.SKY).pixmap(256, 256).save(str(png))
    Image.open(png).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
    app.quit()


def main():
    icon = ROOT / "assets" / "saykey.ico"
    make_ico(icon)
    PyInstaller.__main__.run([
        str(ROOT / "SayKey.pyw"), "--name", "SayKey", "--noconfirm", "--windowed", "--onedir",
        "--icon", str(icon),
        "--collect-data", "faster_whisper",      # Silero VAD model
        "--collect-binaries", "ctranslate2",
        "--collect-data", "_sounddevice_data",   # PortAudio DLL
        "--exclude-module", "tkinter",
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
    ])
    archive = shutil.make_archive(str(ROOT / "dist" / f"SayKey-{__version__}-windows-x64"), "zip",
                                  ROOT / "dist", "SayKey")
    print(f"Built {archive}")


if __name__ == "__main__":
    main()
