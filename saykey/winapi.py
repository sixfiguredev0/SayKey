"""Windows integration: global hotkey, Desktop folder, autostart, memory trimming."""
import ctypes
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
import sys
from uuid import uuid4
import winreg

KEY_LABEL = "Ctrl+Alt+O"
HOTKEY_ID = 1
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LAUNCHER = Path(__file__).resolve().parent.parent / "SayKey.pyw"


def listen_for_hotkey(events):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    modifiers = 0x0002 | 0x0001 | 0x4000  # Ctrl, Alt, ignore auto-repeat
    if not user32.RegisterHotKey(None, HOTKEY_ID, modifiers, ord("O")):
        events.put(("hotkey_failed", None))
        return

    message = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and message.wParam == HOTKEY_ID:
                events.put(("hotkey", None))
    finally:
        user32.UnregisterHotKey(None, HOTKEY_ID)


def desktop_directory():
    path = ctypes.create_unicode_buffer(260)
    result = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, path)
    if result != 0:
        raise OSError(f"Windows Desktop folder is unavailable (0x{result & 0xffffffff:08X}).")
    return Path(path.value)


def save_transcript(text, folder):
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = folder / f"SayKey_{timestamp}_{uuid4().hex[:8]}.txt"
    with path.open("x", encoding="utf-8") as file:
        file.write(text + "\n")
    return path


def trim_memory():
    """Hand idle pages back to Windows; they page back in on the next hotkey."""
    import gc

    gc.collect()
    ctypes.windll.kernel32.K32EmptyWorkingSet(ctypes.c_void_p(-1))  # -1 = this process, as a 64-bit handle


def startup_command():
    if getattr(sys, "frozen", False):  # packaged SayKey.exe
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" -B "{LAUNCHER}"'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, "SayKey")[0] == startup_command()
    except OSError:
        return False


def set_autostart(enabled):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "SayKey", 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, "SayKey")
            except FileNotFoundError:
                pass
