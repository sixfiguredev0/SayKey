"""The tray app and the frosted-glass popup (Qt)."""
from collections import deque
from dataclasses import dataclass, field
import ctypes
from ctypes import wintypes
import os
import sys
from threading import Event, Lock, Thread
from time import monotonic
from webbrowser import open as open_url

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont, QGuiApplication, QIcon,
                           QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QBoxLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .accounts import AccountError, AccountStore, USAGE_URL
from .cleanup import CleanupCancellation, CleanupError, cleanup_transcript
from .config import ENGINES, LANGUAGES, WHISPER_MODELS, effective_deepgram_key, load_config, save_config
from .engines import SAMPLE_RATE, Deepgram, DeepgramError, model_folder, transcribe
from .settings import SettingsWindow
from .winapi import (KEY_LABEL, WM_QUIT, autostart_enabled, desktop_directory, listen_for_hotkey,
                     save_transcript, set_autostart, trim_memory)

ICONS = {}  # filled by run_app once a QApplication exists

INK, TEXT, MUTED = QColor(18, 23, 34), QColor("#EEF2F7"), QColor("#A3ADBB")
SKY, RED, GREEN = QColor("#7CC4FF"), QColor("#FF5D5D"), QColor("#6EE7A0")
CLEANUP_SECONDS = 5
MAX_RECORDING_SECONDS = 300

def windows_motion_enabled():
    enabled = wintypes.BOOL(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(enabled.value)


def foreground_window():
    get_foreground = ctypes.windll.user32.GetForegroundWindow
    get_foreground.restype = wintypes.HWND
    return get_foreground()


def activate_window(handle):
    if handle:
        set_foreground = ctypes.windll.user32.SetForegroundWindow
        set_foreground.argtypes = [wintypes.HWND]
        set_foreground(handle)


def draw_mic(painter, cx, cy, size, color):
    """Microphone glyph centred on (cx, cy); size is the full glyph height."""
    unit = size / 20
    pen = QPen(color, max(1.5, 1.8 * unit))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(QRectF(cx - 3.5 * unit, cy - 10 * unit, 7 * unit, 12 * unit),
                            3.5 * unit, 3.5 * unit)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawArc(QRectF(cx - 6.5 * unit, cy - 6 * unit, 13 * unit, 11 * unit), 180 * 16, 180 * 16)
    painter.drawLine(QPointF(cx, cy + 5 * unit), QPointF(cx, cy + 9 * unit))

def make_icon(color):
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(INK)
    painter.drawEllipse(2, 2, 60, 60)
    draw_mic(painter, 32, 31, 40, color)
    painter.end()
    return QIcon(pixmap)


class Bus(QObject):
    event = Signal(str, object)

    def put(self, item):  # same interface as a Queue, safe to call from any thread
        self.event.emit(*item)


@dataclass(eq=False)
class CleanupAttempt:
    account_id: str
    original: str
    deadline: float
    cancelled: CleanupCancellation = field(default_factory=CleanupCancellation)


@dataclass(eq=False)
class ModelLoad:
    name: str
    ready: Event = field(default_factory=Event)
    model: object = None
    failed: bool = False


@dataclass(frozen=True)
class TranscriptionOptions:
    key: str
    model_name: str
    language: str | None


@dataclass(eq=False)
class AudioCapture:
    options: TranscriptionOptions
    rate: int
    chunks: list = field(default_factory=list)
    frames: int = 0
    level: float = 0.0
    overflow: bool = False
    limit_reached: bool = False
    cloud_reachable: bool | None = None


class Wave(QWidget):
    """The voice itself: live bars while recording, a sweep while transcribing."""

    BARS = 46

    def __init__(self):
        super().__init__()
        self.levels = deque([0.0] * self.BARS, maxlen=self.BARS)
        self.mode = "ready"
        self.phase = 0.0
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def reset(self):
        self.levels.extend([0.0] * self.BARS)
        self.update()

    def push(self, level):
        self.levels.append(min(1.0, (level * 9) ** 0.7))
        self.update()

    def advance(self):
        self.phase = (self.phase + 0.045) % 1.4
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        step = self.width() / self.BARS
        mid = self.height() / 2
        animate = self.mode == "processing" and windows_motion_enabled()
        for index, level in enumerate(self.levels):
            position = index / (self.BARS - 1)
            height = max(3.0, level * (self.height() - 6))
            if self.mode == "recording":
                color = QColor(RED)
                color.setAlphaF(0.35 + 0.65 * position)  # older sound fades out to the left
            elif self.mode == "processing":
                glow = max(0.0, 1 - abs(position - self.phase + 0.2) * 5) if animate else 0.4
                color = QColor(SKY)
                color.setAlphaF(0.25 + 0.75 * glow)
            else:
                color = QColor(MUTED)
                color.setAlphaF(0.30)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(index * step + step * 0.3, mid - height / 2,
                                           step * 0.4, height), 1.5, 1.5)

class MicButton(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(56, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.live = False
        self.pulse = 0.0

    def advance(self):
        self.pulse = (self.pulse + 0.035) % 1.0
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        center = QPointF(28, 28)
        if self.live and windows_motion_enabled():  # one ring breathing outward while the mic is open
            ring = QColor(RED)
            ring.setAlphaF(0.45 * (1 - self.pulse))
            painter.setPen(QPen(ring, 2))
            painter.drawEllipse(center, 19 + 8 * self.pulse, 19 + 8 * self.pulse)
        fill = QColor(RED) if self.live else QColor(SKY)
        if not self.live:
            fill.setAlphaF(0.30 if self.underMouse() and self.isEnabled() else 0.16)
        if not self.isEnabled():
            fill = QColor(255, 255, 255, 14)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 2) if self.hasFocus() else Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(center, 20, 20)
        glyph = TEXT if self.live else (SKY if self.isEnabled() else MUTED)
        draw_mic(painter, 28, 27, 22, glyph)

class Keycaps(QWidget):
    """Context hints drawn as real keycaps, e.g. [Ctrl][C] Copy all."""

    def __init__(self):
        super().__init__()
        self.hints = []
        self.font = QFont("Segoe UI Variable Text", 9)
        self.setMinimumHeight(28)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_hints(self, hints):
        self.hints = hints
        names = "; ".join(f"{'+'.join(keys)} {label}" for keys, label in hints)
        self.setAccessibleName(f"Shortcuts: {names}")
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self.font)
        metrics = painter.fontMetrics()
        x, cap_h = 0.0, 20
        y = (self.height() - cap_h) / 2
        for keys, label in self.hints:
            for key in keys:
                width = max(cap_h, metrics.horizontalAdvance(key) + 12)
                rect = QRectF(x, y, width, cap_h)
                painter.setPen(QPen(QColor(255, 255, 255, 46), 1))
                painter.setBrush(QColor(255, 255, 255, 16))
                painter.drawRoundedRect(rect, 5, 5)
                painter.setPen(TEXT)
                painter.drawText(rect, Qt.AlignCenter, key)
                x += width + 3
            painter.setPen(MUTED)
            x += 4
            painter.drawText(QRectF(x, y, 200, cap_h), Qt.AlignVCenter, label)
            x += metrics.horizontalAdvance(label) + 18

class Popup(QWidget):
    def __init__(self, owner):
        # A real top-level window (not a tool window) so it has a taskbar button while open.
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("SayKey")
        self.setFixedWidth(640)
        self.previous_window = None
        self.fade_preview = QLabel(
            None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput,
        )
        self.fade_preview.setAttribute(Qt.WA_TranslucentBackground)
        self.fade_preview.setAttribute(Qt.WA_ShowWithoutActivating)
        self.fade_preview.setFocusPolicy(Qt.NoFocus)
        self.dismiss_fade = QPropertyAnimation(self.fade_preview, b"windowOpacity", self)
        self.dismiss_fade.setDuration(140)
        self.dismiss_fade.setEasingCurve(QEasingCurve.OutCubic)
        self.dismiss_fade.setEndValue(0.0)
        self.dismiss_fade.finished.connect(self.clear_preview)
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.setStyleSheet("""
            QWidget { color: #EEF2F7; font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 14px; }
            QLabel#title { font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 24px;
                           font-weight: 300; }
            QLabel#subtitle { color: #A3ADBB; font-size: 13px; }
            QPlainTextEdit { background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.07);
                             border-radius: 14px; padding: 10px 12px; font-size: 16px;
                             selection-background-color: rgba(124,196,255,0.40); }
            QPlainTextEdit:focus { border: 1px solid rgba(124,196,255,0.45); }
            QPushButton { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.10);
                          border-radius: 10px; padding: 8px 18px; min-height: 20px; }
            QPushButton:hover { background: rgba(255,255,255,0.13); }
            QPushButton:focus { border: 1px solid #EEF2F7; }
            QPushButton:disabled { color: rgba(238,242,247,0.32); background: rgba(255,255,255,0.03);
                                   border-color: rgba(255,255,255,0.05); }
            QPushButton#primary:enabled { background: #7CC4FF; color: #0A1726; border: none;
                                          font-weight: 600; }
            QPushButton#primary:enabled:hover { background: #9AD2FF; }
            QPushButton#primary:enabled:focus { border: 2px solid #EEF2F7; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(14)
        self.mic = MicButton()
        self.mic.clicked.connect(owner.toggle)
        header.addWidget(self.mic)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = QLabel("Ready to listen", objectName="title")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setMinimumWidth(232)
        self.subtitle = QLabel("", objectName="subtitle")
        self.subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        words.addStretch()
        words.addWidget(self.title)
        words.addWidget(self.subtitle)
        words.addStretch()
        header.addLayout(words)
        self.wave = Wave()
        header.addWidget(self.wave, 1)
        layout.addLayout(header)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(f"Press {KEY_LABEL} and start talking. Your words land here.")
        self.editor.setFixedHeight(136)
        self.editor.setAccessibleName("Transcript")
        self.editor.installEventFilter(self)
        self.editor.setContextMenuPolicy(Qt.CustomContextMenu)
        self.editor.customContextMenuRequested.connect(self.show_editor_menu)
        self.editor.textChanged.connect(owner.update_buttons)
        layout.addWidget(self.editor)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.keys = Keycaps()
        footer.addWidget(self.keys, 1)
        self.actions = QBoxLayout(QBoxLayout.LeftToRight)
        self.actions.setSpacing(8)
        self.original = QPushButton("Use original", clicked=owner.use_original)
        self.original.hide()
        self.save = QPushButton("Save to Desktop", clicked=owner.save)
        self.copy = QPushButton("Copy", objectName="primary", clicked=owner.copy)
        for button in (self.original, self.save, self.copy):
            button.setCursor(Qt.PointingHandCursor)
            self.actions.addWidget(button)
        footer.addLayout(self.actions)
        layout.addLayout(footer)

        QShortcut(QKeySequence("Esc"), self, owner.escape)
        QShortcut(QKeySequence.Copy, self, lambda: owner.copy(selection=True))
        QShortcut(QKeySequence("Ctrl+S"), self, owner.save)
        QShortcut(QKeySequence("Ctrl+Return"), self, owner.toggle)

    def eventFilter(self, watched, event):
        if event.type() == event.Type.KeyPress and event.matches(QKeySequence.Copy):
            self.owner.copy(selection=True)
            return True
        return super().eventFilter(watched, event)

    def editor_menu(self):
        menu = self.editor.createStandardContextMenu()
        for action in menu.actions():
            if action.objectName() == "edit-copy":
                copy = QAction(action.text(), menu, enabled=self.owner.can_copy())
                copy.setObjectName("edit-copy")
                copy.triggered.connect(lambda: self.owner.copy(selection=True))
                menu.insertAction(action, copy)
                menu.removeAction(action)
                break
        return menu

    def show_editor_menu(self, point):
        menu = self.editor_menu()
        menu.exec(self.editor.viewport().mapToGlobal(point))
        menu.deleteLater()

    def fit_to_screen(self, area):
        width = min(640, area.width())
        compact = width < 560 or area.height() < 300
        margin, gap = (10, 6) if compact else (22, 14)
        vertical_margin = 6 if compact else 18
        self.layout().setContentsMargins(margin, vertical_margin, margin, vertical_margin)
        self.layout().setSpacing(gap)
        self.title.setMinimumWidth(0 if compact else 232)
        self.wave.setVisible(not compact)
        self.keys.setVisible(not compact)
        self.save.setText("Save" if compact else "Save to Desktop")
        self.save.setAccessibleName("Save to Desktop")
        buttons = (self.original, self.save, self.copy)
        for button in buttons:
            button.setStyleSheet("QPushButton { padding: 2px 6px; }" if compact else "")
        spacing = 2 * self.actions.spacing()
        sizes = [button.sizeHint() for button in buttons]
        stacked = sum(size.width() for size in sizes) + 2 * margin + spacing > width
        self.actions.setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)
        footer_height = sum(size.height() for size in sizes) + spacing if stacked else max(
            size.height() for size in sizes
        )
        available_height = area.height() - 2 * vertical_margin - 2 * gap - self.mic.height() - footer_height
        self.editor.setFixedHeight(min(136, max(20, available_height)))
        self.setFixedWidth(width)
        self.setMinimumHeight(0)
        self.adjustSize()
        top = min(area.top() + area.height() // 6, area.bottom() - self.height() + 1)
        self.move(area.left() + (area.width() - self.width()) // 2, max(area.top(), top))

    def animate_opacity(self, target, duration, easing):
        self.fade.stop()
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(target)
        self.fade.setDuration(duration)
        self.fade.setEasingCurve(easing)
        self.fade.start()

    def dismiss(self):
        if not self.isVisible():
            return
        restore = self.previous_window if foreground_window() == int(self.winId()) else None
        animate = self.owner.animate_popup() and not self.isMinimized()
        if animate:
            snapshot, geometry, opacity = self.grab(), self.geometry(), self.windowOpacity()
        self.hide()
        if restore and foreground_window() != restore:
            activate_window(restore)
        if animate:
            self.fade_preview.setPixmap(snapshot)
            self.fade_preview.setGeometry(geometry)
            self.fade_preview.setWindowOpacity(opacity)
            self.fade_preview.show()
            self.dismiss_fade.setStartValue(opacity)
            self.dismiss_fade.start()

    def clear_preview(self):
        self.dismiss_fade.stop()
        self.fade_preview.hide()
        self.fade_preview.clear()

    def reset_fade(self):
        self.fade.stop()
        self.setWindowOpacity(1.0)

    def closeEvent(self, event):
        event.ignore()
        self.owner.escape()

    def hideEvent(self, event):
        self.reset_fade()
        QTimer.singleShot(1500, lambda: self.isVisible() or trim_memory())
        super().hideEvent(event)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        tint = QColor(INK)
        tint.setAlpha(70)
        painter.fillPath(path, tint)
        edge = QLinearGradient(0, 0, 0, self.height())  # light catches the top edge of the glass
        edge.setColorAt(0, QColor(255, 255, 255, 70))
        edge.setColorAt(0.5, QColor(255, 255, 255, 22))
        edge.setColorAt(1, QColor(255, 255, 255, 34))
        painter.setPen(QPen(edge, 1))
        painter.drawPath(path)

    def apply_glass(self):
        hwnd = int(self.winId())

        class Accent(ctypes.Structure):
            _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int),
                        ("color", ctypes.c_uint), ("animation", ctypes.c_int)]

        class Data(ctypes.Structure):
            _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p),
                        ("size", ctypes.c_size_t)]

        accent = Accent(4, 2, 0x78221712, 0)  # acrylic blur tinted ink #121722, AABBGGRR
        data = Data(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(  # Windows 11 rounded corners
            hwnd, 33, ctypes.byref(ctypes.c_int(2)), ctypes.sizeof(ctypes.c_int))

class SayKey(QObject):
    def __init__(self, model_override=None):
        super().__init__()
        self.config = load_config()
        if model_override:
            self.config["whisper_model"] = model_override
        self.state = "ready"  # recording never waits for Whisper; only the offline fallback does
        self.stream = None
        self.capture = None
        self.started = 0
        self.model_load = None
        self.model_lock = Lock()
        self.deepgram = Deepgram()
        self.deepgram_down = None
        self.accounts = AccountStore()
        self.account_busy = False
        self.signing_out_account = None
        self.recording_account = None
        self.pending_cleanup = None
        self.original_transcript = None
        self.settings = None
        self.model_download = None
        self.model_download_status = ""

        self.bus = Bus(self)
        self.bus.event.connect(self.on_event, Qt.QueuedConnection)
        self.cleanup_timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.cleanup_timer.timeout.connect(self.cleanup_timed_out)
        self.popup = Popup(self)
        self.popup.apply_glass()
        self.tray = QSystemTrayIcon(ICONS['idle'])
        self.tray.setToolTip(f"SayKey ({KEY_LABEL} to dictate)")
        self.tray.setContextMenu(self.build_menu())
        self.tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.Trigger and self.show())
        self.tray.show()

        self.hotkey = Thread(target=listen_for_hotkey, args=(self.bus,), daemon=True)
        self.hotkey.start()
        # Idle cost is ~zero: Whisper loads only when needed and the timer runs only while recording.
        self.timer = QTimer(interval=33, timeout=self.tick)
        self.update_badge()
        self.update_buttons()

    # ---------- tray menu ----------
    def build_menu(self):
        menu = QMenu()
        menu.addAction("Open SayKey", self.show)
        menu.addAction("Settings…", self.show_settings)
        menu.addSeparator()
        self.tray_options = {}

        def radio(title, options, key):
            sub = menu.addMenu(title)
            group = QActionGroup(sub)
            for value, label in options.items():
                action = QAction(label, sub, checkable=True, checked=self.config[key] == value)
                action.triggered.connect(lambda _=False, v=value: self.set_option(key, v))
                group.addAction(action)
                sub.addAction(action)
                self.tray_options[action] = (key, value)

        radio("Engine", ENGINES, "engine")
        radio("Language", {name: name for name in LANGUAGES}, "language")
        radio("Whisper model", WHISPER_MODELS, "whisper_model")
        self.account_menu = menu.addMenu("Accounts")
        self.account_menu.aboutToShow.connect(self.populate_account_menu)
        menu.addSeparator()
        copy = QAction("Copy automatically when done", menu, checkable=True,
                       checked=self.config["auto_copy"])
        copy.triggered.connect(lambda on: self.set_option("auto_copy", on))
        self.tray_options[copy] = ("auto_copy", True)
        menu.addAction(copy)
        boot = QAction("Start with Windows", menu, checkable=True, checked=autostart_enabled())
        boot.triggered.connect(self.set_startup)
        menu.addAction(boot)
        menu.addSeparator()
        menu.addAction("Set Deepgram API key…", lambda: self.ask_key())
        menu.addAction("Download offline Whisper model", self.download_model)
        menu.addSeparator()
        menu.addAction("Quit SayKey", self.exit)
        menu.aboutToShow.connect(self.sync_tray_options)
        self.tray_startup = boot
        self.menu = menu  # keep a reference so Qt does not collect it
        return menu

    def sync_tray_options(self):
        for action, (key, value) in self.tray_options.items():
            action.setChecked(self.config[key] == value)
        self.tray_startup.setChecked(self.startup_enabled())

    def show_settings(self):
        if self.settings is None:
            self.settings = SettingsWindow(self)
        self.settings.sync_options()
        self.settings.refresh_accounts(prefer_active=True)
        self.update_download_status()
        self.settings.showNormal()
        self.settings.raise_()
        self.settings.activateWindow()

    def startup_enabled(self):
        return autostart_enabled()

    def set_startup(self, enabled):
        try:
            set_autostart(enabled)
        except OSError:
            QMessageBox.warning(self.settings, "SayKey Settings", "Windows could not update the startup setting.")
        self.sync_tray_options()
        if self.settings:
            self.settings.sync_options()

    def populate_account_menu(self):
        menu = self.account_menu
        menu.clear()
        cleanup = menu.addAction("Clean up transcripts with ChatGPT")
        cleanup.setCheckable(True)
        cleanup.setChecked(self.config["chatgpt_cleanup"])
        cleanup.toggled.connect(lambda on: self.set_option("chatgpt_cleanup", on))
        menu.addSeparator()
        try:
            profiles = self.accounts.profiles()
            active_id = self.accounts.active_id
        except AccountError as error:
            menu.addAction(str(error)).setEnabled(False)
            profiles, active_id = [], None

        for profile in profiles:
            active = profile.id == active_id
            label = profile.label.replace("&", "&&")
            if active:
                label += " (active)"
            account = menu.addMenu(label)
            if profile.authorized:
                select = account.addAction(
                    "Use this account", lambda p=profile.id: self.account_action("select", p))
                select.setEnabled(not active)
                sign_in_label = "Sign in again…"
            else:
                sign_in_label = "Sign in and allow plan usage…"
            account.addAction(sign_in_label, lambda p=profile.id: self.account_action("sign_in", p))
            account.addAction("Sign out", lambda p=profile.id: self.account_action("sign_out", p))
            account.setEnabled(not self.account_busy)

        add = menu.addAction("Continue with ChatGPT…", lambda: self.account_action("sign_in"))
        add.setEnabled(not self.account_busy)
        menu.addAction("Manage usage", lambda: open_url(USAGE_URL))
        if self.account_busy:
            menu.addAction("Account action in progress…").setEnabled(False)

    def account_action(self, action, profile_id=None):
        if self.account_busy:
            return
        self.account_busy = True
        if self.settings:
            self.settings.refresh_accounts()
            self.settings.show_status(self.settings.account_status, "Account action in progress…")
        if action == "sign_out":
            self.signing_out_account = profile_id
            if self.recording_account == profile_id:
                self.recording_account = None
            if self.pending_cleanup and self.pending_cleanup.account_id == profile_id:
                self.complete_cleanup(self.pending_cleanup, "", "")

        def work():
            try:
                if action == "sign_in":
                    profile = self.accounts.sign_in(profile_id)
                    message = (f"{profile.label} can use its ChatGPT plan for cleanup."
                               if profile.authorized else "Signed in. Plan usage needs authorization.")
                elif action == "select":
                    self.accounts.select(profile_id)
                    message = "This account will be used for the next dictation."
                else:
                    confirmed = self.accounts.sign_out(profile_id)
                    message = ("Signed out." if confirmed else
                               "Signed out on this device. Manage the connection in ChatGPT settings.")
            except AccountError as error:
                message = str(error)
            except Exception:
                message = "The account action could not be completed."
            self.bus.put(("account_action_done", message))

        Thread(target=work, daemon=True).start()

    def selected_cleanup_account(self):
        if not self.config["chatgpt_cleanup"]:
            return None
        try:
            active_id = self.accounts.active_id
            if active_id is None or active_id == self.signing_out_account:
                return None
            for profile in self.accounts.profiles():
                if profile.id == active_id and profile.authorized:
                    return active_id
        except AccountError:
            pass  # Dictation is still available if account storage cannot be read.
        return None

    def ask_key(self, parent=None):
        key, ok = QInputDialog.getText(parent, "Deepgram API key",
                                       "Paste your key from console.deepgram.com.\n"
                                       "Leave empty to use offline Whisper only.",
                                       QLineEdit.Password, self.config["deepgram_key"])
        if ok:
            self.set_option("deepgram_key", key.strip())

    def download_model(self):
        if self.model_download:
            return
        name = self.config["whisper_model"]
        self.model_download = name
        self.model_download_status = f"Downloading the {name} model…"
        self.update_download_status()
        self.tray.showMessage("Downloading Whisper", f"Fetching the {name} model in the background.",
                              QSystemTrayIcon.NoIcon, 3000)

        def work():
            try:
                model_folder(name, offline=False)
                self.bus.put(("downloaded", name))
            except Exception:
                self.bus.put(("download_failed", name))

        Thread(target=work, daemon=True).start()

    def update_download_status(self):
        if self.settings:
            self.settings.download_button.setEnabled(self.model_download is None)
            self.settings.show_status(self.settings.download_status, self.model_download_status)

    def set_option(self, key, value):
        previous = self.config[key]
        if value == previous:
            return
        self.config[key] = value
        try:
            save_config(self.config)
        except OSError:
            self.config[key] = previous
            QMessageBox.warning(self.settings, "SayKey Settings", "SayKey could not save this setting.")
        else:
            if key == "whisper_model" and self.model_load and self.state == "ready":
                self.load_model()
            if key == "popup_motion" and not value:
                self.popup.clear_preview()
                self.popup.reset_fade()
        self.update_badge()
        self.sync_tray_options()
        if self.settings:
            self.settings.sync_options()

    def use_deepgram(self):
        return self.config["engine"] == "auto" and bool(effective_deepgram_key(self.config))

    def update_badge(self):
        if self.use_deepgram() and not self.deepgram_down:
            engine = "Deepgram"
        else:
            engine = f"Offline Whisper {self.config['whisper_model']}"
        language = self.config["language"]
        self.popup.subtitle.setText(f"{engine}, {language.lower() if language == 'Auto-detect' else language}")

    # ---------- window ----------
    def animate_popup(self):
        return self.config["popup_motion"] and windows_motion_enabled()

    def show(self):
        popup = self.popup
        opening = not popup.isVisible() or popup.isMinimized()
        animate = opening and self.animate_popup()
        popup.clear_preview()
        previous = foreground_window()
        if previous != int(popup.winId()):
            popup.previous_window = previous
        if opening:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            popup.fit_to_screen(screen.availableGeometry())
            if animate:
                popup.setWindowOpacity(0.72)
        popup.showNormal()
        if animate:
            popup.animate_opacity(1.0, 155, QEasingCurve.OutCubic)
        popup.raise_()
        popup.activateWindow()
        # The hotkey press gives this process the right to take the foreground.
        activate_window(int(popup.winId()))
        popup.editor.setFocus()

    def escape(self):
        if self.state == "recording":
            self.stop_recording(discard=True)
        if self.state == "processing":
            self.popup.showMinimized()  # stays in the taskbar while it works
        else:
            self.popup.dismiss()

    def set_state(self, state, status):
        self.state = state
        animate = state == "recording" or (state == "processing" and windows_motion_enabled())
        self.timer.start() if animate else self.timer.stop()
        self.popup.title.setText(status)
        if state == "recording":
            self.popup.wave.reset()
        self.popup.wave.mode = state
        self.popup.wave.update()
        self.popup.mic.live = state == "recording"
        self.popup.mic.pulse = 0.0
        self.tray.setIcon(ICONS['live'] if state == "recording" else ICONS['idle'])
        self.update_buttons()

    def update_buttons(self):
        popup = self.popup
        busy = self.state in ("recording", "processing")
        has_text = bool(self.text()) and not busy
        has_original = not busy and self.original_transcript is not None
        popup.editor.setReadOnly(busy)
        popup.copy.setEnabled(has_text)
        popup.save.setEnabled(has_text)
        popup.original.setVisible(has_original)
        popup.mic.setEnabled(self.state in ("ready", "recording"))
        popup.mic.setAccessibleName("Stop recording" if self.state == "recording" else "Start recording")
        popup.mic.setToolTip(f"{popup.mic.accessibleName()} ({KEY_LABEL})")
        popup.mic.update()
        hotkey = KEY_LABEL.split("+")
        if self.state == "recording":
            hints = [(hotkey, "Stop"), (["Esc"], "Discard")]
        elif self.state == "processing":
            hints = [(["Esc"], "Minimize while processing")]
        elif has_text:
            hints = [(["Ctrl", "C"], "Copy")]
            if not has_original:
                hints += [(["Ctrl", "S"], "Save"), (["Esc"], "Close")]
        else:
            hints = [(hotkey, "Start"), (["Esc"], "Close")]
        popup.keys.set_hints(hints)

    def text(self):
        return self.popup.editor.toPlainText().strip()

    def tick(self):
        if self.state == "recording":
            if self.capture.limit_reached or monotonic() - self.started >= MAX_RECORDING_SECONDS:
                self.stop_recording(reason="limit")
                return
            try:
                stream_active = self.stream.active
            except Exception:
                stream_active = False
            if not stream_active:
                self.stop_recording(reason="interrupted")
                return
            minutes, seconds = divmod(int(monotonic() - self.started), 60)
            self.popup.title.setText(f"{minutes}:{seconds:02d}")
            self.popup.wave.push(self.capture.level)
            self.popup.mic.advance()
        elif self.state == "processing":
            self.popup.wave.advance()

    # ---------- events from threads ----------
    @Slot(str, object)
    def on_event(self, event, value):
        if event == "hotkey":
            self.show()
            self.toggle()
        elif event == "hotkey_failed":
            QMessageBox.warning(None, "SayKey", f"{KEY_LABEL} is already in use. "
                                "SayKey may already be running.")
            self.exit()
        elif event == "model_load_failed":
            if value is self.model_load and value.name == self.config["whisper_model"]:
                self.tray.showMessage("Offline Whisper could not load",
                                      "Use Download offline Whisper model in the tray menu.",
                                      QSystemTrayIcon.Warning, 6000)
        elif event == "audio_finished":
            if self.state == "recording" and value is self.capture:
                self.stop_recording(reason="limit" if value.limit_reached else "interrupted")
        elif event == "deepgram_warm_failed":
            if self.state == "recording" and value is self.capture:
                self.load_model(value.options.model_name)
        elif event == "downloaded":
            self.model_download = None
            self.model_download_status = f"The {value} model is ready for offline use."
            self.update_download_status()
            self.tray.showMessage("Offline Whisper ready", f"The {value} model works without internet now.",
                                  QSystemTrayIcon.NoIcon, 3000)
        elif event == "download_failed":
            self.model_download = None
            self.model_download_status = f"Could not download the {value} model. Check your connection and retry."
            self.update_download_status()
            self.tray.showMessage("Offline model download failed", self.model_download_status,
                                  QSystemTrayIcon.Warning, 4500)
        elif event == "deepgram_down":
            if self.deepgram_down != value:
                self.tray.showMessage("Deepgram unavailable",
                                      f"{value} Switching to local Whisper.",
                                      QSystemTrayIcon.Warning, 4000)
            self.deepgram_down = value
            self.update_badge()
        elif event == "deepgram_up":
            self.deepgram_down = None
            if self.use_deepgram():
                with self.model_lock:
                    self.model_load = None  # Back online: free Whisper's memory.
            self.update_badge()
        elif event == "transcript":
            self.on_transcript(value)
        elif event == "cleanup_done":
            self.complete_cleanup(*value)
        elif event == "account_action_done":
            self.account_busy = False
            self.signing_out_account = None
            if self.settings:
                self.settings.refresh_accounts(prefer_active=True)
                self.settings.show_status(self.settings.account_status, value)
            self.tray.showMessage("ChatGPT accounts", value, QSystemTrayIcon.NoIcon, 5000)
        elif event == "transcribe_failed":
            self.recording_account = None
            self.set_state("ready", "Transcription failed")
            QMessageBox.critical(None, "SayKey", value)

    def on_transcript(self, text):
        account_id, self.recording_account = self.recording_account, None
        if not text.strip() or account_id is None:
            self.finish(text)
            return

        attempt = CleanupAttempt(account_id, text, monotonic() + CLEANUP_SECONDS)
        self.pending_cleanup = attempt
        self.set_state("processing", "ChatGPT cleanup…")
        self.cleanup_timer.start(CLEANUP_SECONDS * 1000)

        def work():
            try:
                remaining = attempt.deadline - monotonic()
                if attempt.cancelled.is_set() or remaining <= 0:
                    return
                token = self.accounts.access_token(attempt.account_id, timeout=remaining)
                remaining = attempt.deadline - monotonic()
                if attempt.cancelled.is_set() or remaining <= 0:
                    return
                cleaned = cleanup_transcript(text, token, timeout=remaining, cancellation=attempt.cancelled)
            except (AccountError, CleanupError) as error:
                self.bus.put(("cleanup_done", (attempt, "", str(error))))
            except Exception:
                self.bus.put(("cleanup_done", (attempt, "", "ChatGPT cleanup failed.")))
            else:
                self.bus.put(("cleanup_done", (attempt, cleaned, "")))

        Thread(target=work, daemon=True).start()

    def cleanup_timed_out(self):
        if self.pending_cleanup is not None:
            self.complete_cleanup(self.pending_cleanup, "", "ChatGPT cleanup took too long.")

    def complete_cleanup(self, attempt, cleaned, error):
        if self.pending_cleanup is not attempt:
            return
        self.pending_cleanup = None
        attempt.cancelled.set()
        self.cleanup_timer.stop()
        if monotonic() >= attempt.deadline:
            cleaned, error = "", "ChatGPT cleanup took too long."
        if cleaned.strip():
            self.finish(cleaned, original=attempt.original)
        else:
            self.finish(attempt.original, status="Original transcript")
            if error:
                self.tray.showMessage("Original transcript ready", error, QSystemTrayIcon.NoIcon, 4500)

    def finish(self, text, *, original=None, status=None):
        if not text:
            self.set_state("ready", "No speech detected")
            return
        self.original_transcript = original
        self.popup.editor.setPlainText(text)
        self.popup.editor.moveCursor(self.popup.editor.textCursor().MoveOperation.End)
        copied = self.config["auto_copy"]
        if copied:
            QApplication.clipboard().setText(text)
        self.set_state("ready", status or ("Copied to clipboard" if copied else "Done"))
        if not self.popup.isActiveWindow():
            QApplication.alert(self.popup)  # flash the taskbar button
            if copied:
                self.tray.showMessage("Transcript copied", "The transcript is on your clipboard.",
                                      QSystemTrayIcon.NoIcon, 2500)

    def use_original(self):
        if self.state != "ready" or self.original_transcript is None:
            return
        original, self.original_transcript = self.original_transcript, None
        self.popup.editor.setPlainText(original)
        self.popup.editor.moveCursor(self.popup.editor.textCursor().MoveOperation.End)
        self.set_state("ready", "Original transcript")

    # ---------- recording ----------
    def load_model(self, name=None):
        name = name or self.config["whisper_model"]
        with self.model_lock:
            current = self.model_load
            if current is not None and current.name == name and not current.failed:
                return current
            load = ModelLoad(name)
            self.model_load = load

        def work():
            try:
                from faster_whisper import WhisperModel

                load.model = WhisperModel(str(model_folder(name, offline=True)), device="cpu",
                                          compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
            except Exception:
                load.failed = True
                self.bus.put(("model_load_failed", load))
            finally:
                load.ready.set()

        Thread(target=work, daemon=True).start()
        return load

    def toggle(self):
        if self.state == "ready":
            self.start_recording()
        elif self.state == "recording":
            self.stop_recording()

    def start_recording(self):
        self.recording_account = self.selected_cleanup_account()
        options = TranscriptionOptions(
            effective_deepgram_key(self.config) if self.config["engine"] == "auto" else "",
            self.config["whisper_model"],
            LANGUAGES[self.config["language"]],
        )
        try:
            import sounddevice as sd

            try:
                sd.check_input_settings(channels=1, dtype="float32", samplerate=SAMPLE_RATE)
                rate = SAMPLE_RATE
            except sd.PortAudioError:
                rate = int(sd.query_devices(kind="input")["default_samplerate"])

            capture = AudioCapture(options, rate)
            self.capture = capture

            def receive(data, _frames, _time, status):
                capture.overflow |= status.input_overflow
                remaining = MAX_RECORDING_SECONDS * capture.rate - capture.frames
                samples = data[:remaining, 0].copy()
                if samples.size:
                    capture.chunks.append(samples)
                    capture.frames += samples.size
                    capture.level = float((samples ** 2).mean() ** 0.5)
                if samples.size == remaining:
                    capture.limit_reached = True
                    raise sd.CallbackStop

            self.stream = sd.InputStream(
                samplerate=rate, channels=1, dtype="float32", callback=receive,
                finished_callback=lambda: self.bus.put(("audio_finished", capture)),
            )
            capture.rate = round(self.stream.samplerate)
            self.stream.start()
        except Exception as error:
            self.recording_account = None
            self.capture = None
            if self.stream is not None:
                self.stream.close(ignore_errors=True)
                self.stream = None
            self.set_state("ready", "Microphone unavailable")
            QMessageBox.critical(None, "SayKey", str(error))
            return
        self.started = monotonic()
        self.set_state("recording", "0:00")
        if options.key:
            def check():
                capture.cloud_reachable = self.deepgram.warm_up()
                if not capture.cloud_reachable:
                    self.bus.put(("deepgram_warm_failed", capture))

            Thread(target=check, daemon=True).start()
        else:
            self.load_model(options.model_name)

    def stop_recording(self, discard=False, *, reason=None):
        stream, self.stream = self.stream, None
        capture, self.capture = self.capture, None
        if stream is None or capture is None:
            return
        stream.close(ignore_errors=True)
        if discard:
            self.recording_account = None
            self.set_state("ready", "Recording discarded")
            return
        if reason == "limit":
            notice = "Recording reached the five-minute limit."
        elif reason == "interrupted":
            notice = "The microphone stopped unexpectedly."
        elif capture.overflow:
            notice = "The microphone missed part of the recording."
        else:
            notice = ""
        if notice:
            if capture.frames < capture.rate // 4:
                self.recording_account = None
                self.set_state("ready", notice)
                return
            self.tray.showMessage("Recording ended", f"{notice} Transcribing the captured audio.",
                                  QSystemTrayIcon.Warning, 4500)
        self.set_state("processing", "Transcribing…")
        Thread(target=self.run_transcription, args=(capture,), daemon=True).start()

    def run_transcription(self, capture):
        import numpy as np

        rate = capture.rate
        options = capture.options
        try:
            samples = np.concatenate(capture.chunks) if capture.chunks else np.zeros(0, "float32")
            capture.chunks.clear()
            if len(samples) < rate // 4:
                self.bus.put(("transcript", ""))
                return
            if options.key:
                try:
                    if capture.cloud_reachable is False:
                        raise DeepgramError("Could not connect to Deepgram.")
                    text = self.deepgram.transcribe(options.key, samples, rate, options.language)
                except DeepgramError as error:
                    self.bus.put(("deepgram_down", str(error)))
                except Exception:
                    self.bus.put(("deepgram_down", "Deepgram transcription failed."))
                else:
                    self.bus.put(("deepgram_up", None))
                    self.bus.put(("transcript", text))
                    return
            load = self.load_model(options.model_name)
            if not load.ready.wait(60):
                raise RuntimeError("Offline Whisper took too long to load.")
            if load.model is None:
                raise RuntimeError("Offline Whisper is not installed. Use Download offline Whisper model in the tray menu.")
            self.bus.put(("transcript", transcribe(load.model, samples, rate, options.language)))
        except Exception as error:
            self.bus.put(("transcribe_failed", str(error)))

    def can_copy(self):
        return self.state == "ready" and bool(self.popup.editor.toPlainText().strip())

    def copy(self, *, selection=False):
        if not self.can_copy():
            return
        editor = self.popup.editor
        cursor = editor.textCursor()
        text = (cursor.selection().toPlainText()
                if selection and cursor.hasSelection() else editor.toPlainText())
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        if clipboard.text() != text:
            self.popup.title.setText("Could not copy")
            return
        self.popup.title.setText("Copied to clipboard")
        self.popup.dismiss()

    def save(self):
        text = self.text()
        if text and self.state == "ready":
            try:
                save_transcript(text, desktop_directory())
            except OSError as error:
                QMessageBox.critical(None, "Could not save transcript", str(error))
            else:
                self.popup.title.setText("Saved to Desktop")

    def exit(self):
        if self.pending_cleanup:
            self.pending_cleanup.cancelled.set()
        if self.stream is not None:
            self.stream.close(ignore_errors=True)
        if self.hotkey.native_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self.hotkey.native_id, WM_QUIT, 0, 0)
        self.tray.hide()
        QApplication.instance().quit()


def run_app(model_override=None):
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SayKey.Dictation")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    ICONS.update(idle=make_icon(SKY), live=make_icon(RED))
    app.setWindowIcon(ICONS["idle"])
    saykey = SayKey(model_override)
    QTimer.singleShot(3000, trim_memory)
    saykey.tray.showMessage("SayKey is running", f"Press {KEY_LABEL} to dictate.",
                            QSystemTrayIcon.NoIcon, 2500)
    return app.exec()
