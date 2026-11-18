"""The tray app and the frosted-glass popup (Qt)."""
from collections import deque
import ctypes
import os
import sys
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont, QGuiApplication, QIcon,
                           QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .config import LANGUAGES, WHISPER_MODELS, load_config, save_config
from .engines import SAMPLE_RATE, Deepgram, model_folder, transcribe
from .winapi import (KEY_LABEL, WM_QUIT, autostart_enabled, desktop_directory, listen_for_hotkey,
                     save_transcript, set_autostart, trim_memory)

ICONS = {}  # filled by run_app once a QApplication exists

INK, TEXT, MUTED = QColor(18, 23, 34), QColor("#EEF2F7"), QColor("#A3ADBB")
SKY, RED, GREEN = QColor("#7CC4FF"), QColor("#FF5D5D"), QColor("#6EE7A0")
animation = ctypes.c_int(1)
ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(animation), 0)
MOTION = bool(animation.value)  # Windows "Animation effects" setting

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
        for index, level in enumerate(self.levels):
            position = index / (self.BARS - 1)
            height = max(3.0, level * (self.height() - 6))
            if self.mode == "recording":
                color = QColor(RED)
                color.setAlphaF(0.35 + 0.65 * position)  # older sound fades out to the left
            elif self.mode == "processing":
                glow = max(0.0, 1 - abs(position - self.phase + 0.2) * 5) if MOTION else 0.4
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
        if self.live and MOTION:  # one ring breathing outward while the mic is open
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
        self.title.setFixedWidth(232)  # fixed so the waveform never jumps between states
        self.subtitle = QLabel("", objectName="subtitle")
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
        self.editor.textChanged.connect(owner.update_buttons)
        layout.addWidget(self.editor)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.keys = Keycaps()
        footer.addWidget(self.keys, 1)
        self.save = QPushButton("Save to Desktop", clicked=owner.save)
        self.copy = QPushButton("Copy", objectName="primary", clicked=owner.copy)
        for button in (self.save, self.copy):
            button.setCursor(Qt.PointingHandCursor)
            footer.addWidget(button)
        layout.addLayout(footer)

        QShortcut(QKeySequence("Esc"), self, owner.escape)
        QShortcut(QKeySequence("Ctrl+S"), self, owner.save)
        QShortcut(QKeySequence("Ctrl+Return"), self, owner.toggle)

    def eventFilter(self, watched, event):
        # Ctrl+C with nothing selected copies everything; with a selection it copies just that.
        if (event.type() == event.Type.KeyPress and event.matches(QKeySequence.Copy)
                and not self.editor.textCursor().hasSelection()):
            self.owner.copy()
            return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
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

class SayKey:
    def __init__(self, model_override=None):
        self.config = load_config()
        if model_override:
            self.config["whisper_model"] = model_override
        self.state = "ready"  # recording never waits for Whisper; only the offline fallback does
        self.stream = None
        self.chunks = []
        self.level = 0.0
        self.started = 0
        self.model = None
        self.model_ready = Event()
        self.model_name = None
        self.deepgram = Deepgram()
        self.deepgram_down = False
        self.last_engine = ""

        self.bus = Bus()
        self.bus.event.connect(self.on_event)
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
        menu.addSeparator()

        def radio(title, options, key, on_change=None):
            sub = menu.addMenu(title)
            group = QActionGroup(sub)
            for value, label in options.items():
                action = QAction(label, sub, checkable=True, checked=self.config[key] == value)
                action.triggered.connect(lambda _=False, v=value: self.set_option(key, v, on_change))
                group.addAction(action)
                sub.addAction(action)

        radio("Engine", {"auto": "Deepgram, Whisper when offline", "whisper": "Whisper only (offline)"},
              "engine")
        radio("Language", {name: name for name in LANGUAGES}, "language")
        radio("Whisper model", WHISPER_MODELS, "whisper_model",
              lambda: self.model_name and self.load_model())  # reload only if one is in memory
        menu.addSeparator()
        copy = QAction("Copy automatically when done", menu, checkable=True,
                       checked=self.config["auto_copy"])
        copy.toggled.connect(lambda on: self.set_option("auto_copy", on))
        menu.addAction(copy)
        boot = QAction("Start with Windows", menu, checkable=True, checked=autostart_enabled())
        boot.toggled.connect(set_autostart)
        menu.addAction(boot)
        menu.addSeparator()
        menu.addAction("Set Deepgram API key…", self.ask_key)
        menu.addAction("Download offline Whisper model", self.download_model)
        menu.addSeparator()
        menu.addAction("Quit SayKey", self.exit)
        self.menu = menu  # keep a reference so Qt does not collect it
        return menu

    def ask_key(self):
        key, ok = QInputDialog.getText(None, "Deepgram API key",
                                       "Paste your key from console.deepgram.com.\n"
                                       "Leave empty to use offline Whisper only.",
                                       QLineEdit.Password, self.config["deepgram_key"])
        if ok:
            self.set_option("deepgram_key", key.strip())

    def download_model(self):
        name = self.config["whisper_model"]
        self.tray.showMessage("Downloading Whisper", f"Fetching the {name} model in the background.",
                              QSystemTrayIcon.NoIcon, 3000)

        def work():
            try:
                model_folder(name, offline=False)
                self.bus.put(("downloaded", name))
            except Exception as error:
                self.bus.put(("load_failed", str(error)))

        Thread(target=work, daemon=True).start()

    def set_option(self, key, value, on_change=None):
        self.config[key] = value
        save_config(self.config)
        self.update_badge()
        if on_change:
            on_change()

    def use_deepgram(self):
        return self.config["engine"] == "auto" and bool(self.config["deepgram_key"])

    def update_badge(self):
        if self.use_deepgram() and not self.deepgram_down:
            engine = "Deepgram"
        else:
            engine = f"Offline Whisper {self.config['whisper_model']}"
        language = self.config["language"]
        self.popup.subtitle.setText(f"{engine}, {language.lower() if language == 'Auto-detect' else language}")

    # ---------- window ----------
    def show(self):
        popup = self.popup
        if not popup.isVisible() or popup.isMinimized():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            popup.adjustSize()
            popup.move(area.center().x() - popup.width() // 2, area.top() + area.height() // 6)
        popup.showNormal()
        popup.raise_()
        popup.activateWindow()
        # The hotkey press gives this process the right to take the foreground.
        ctypes.windll.user32.SetForegroundWindow(int(popup.winId()))
        popup.editor.setFocus()

    def escape(self):
        if self.state == "recording":
            self.stop_recording(discard=True)
        if self.state == "processing":
            self.popup.showMinimized()  # stays in the taskbar while it works
        else:
            self.popup.hide()

    def set_state(self, state, status):
        self.state = state
        animate = state == "recording" or (state == "processing" and MOTION)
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
        popup.editor.setReadOnly(busy)
        popup.copy.setEnabled(has_text)
        popup.save.setEnabled(has_text)
        popup.mic.setEnabled(self.state in ("ready", "recording"))
        popup.mic.setAccessibleName("Stop recording" if self.state == "recording" else "Start recording")
        popup.mic.setToolTip(f"{popup.mic.accessibleName()} ({KEY_LABEL})")
        popup.mic.update()
        hotkey = KEY_LABEL.split("+")
        if self.state == "recording":
            hints = [(hotkey, "Stop"), (["Esc"], "Discard")]
        elif self.state == "processing":
            hints = [(["Esc"], "Keep working, it copies when done")]
        elif has_text:
            hints = [(["Ctrl", "C"], "Copy all"), (["Ctrl", "S"], "Save"), (["Esc"], "Close")]
        else:
            hints = [(hotkey, "Start"), (["Esc"], "Close")]
        popup.keys.set_hints(hints)

    def text(self):
        return self.popup.editor.toPlainText().strip()

    def tick(self):
        if self.state == "recording":
            minutes, seconds = divmod(int(monotonic() - self.started), 60)
            self.popup.title.setText(f"{minutes}:{seconds:02d}")
            self.popup.wave.push(self.level)
            self.popup.mic.advance()
        elif self.state == "processing":
            self.popup.wave.advance()

    # ---------- events from threads ----------
    def on_event(self, event, value):
        if event == "hotkey":
            self.show()
            self.toggle()
        elif event == "hotkey_failed":
            QMessageBox.warning(None, "SayKey", f"{KEY_LABEL} is already in use. "
                                "SayKey may already be running.")
            self.exit()
        elif event == "ready":
            self.model = value
            self.model_ready.set()
        elif event == "load_failed":
            self.model_ready.set()
            self.tray.showMessage("Offline Whisper could not load",
                                  f"Use Download offline Whisper model in the tray menu. {value}", QSystemTrayIcon.Warning, 6000)
        elif event == "downloaded":
            self.tray.showMessage("Offline Whisper ready", f"The {value} model works without internet now.",
                                  QSystemTrayIcon.NoIcon, 3000)
        elif event == "deepgram_down":
            if not self.deepgram_down:
                self.tray.showMessage("Deepgram unavailable",
                                      "No connection to Deepgram. Switching to offline Whisper.",
                                      QSystemTrayIcon.Warning, 4000)
            self.deepgram_down = True
            self.update_badge()
        elif event == "deepgram_up":
            self.deepgram_down = False
            self.model = self.model_name = None  # back online: free Whisper's memory
            self.update_badge()
        elif event == "transcript":
            self.finish(value)
        elif event == "transcribe_failed":
            self.set_state("ready", "Transcription failed")
            QMessageBox.critical(None, "SayKey", value)

    def finish(self, text):
        if not text:
            self.set_state("ready", "No speech detected")
            return
        self.popup.editor.setPlainText(text)
        self.popup.editor.moveCursor(self.popup.editor.textCursor().MoveOperation.End)
        copied = self.config["auto_copy"]
        if copied:
            QApplication.clipboard().setText(text)
        self.set_state("ready", "Copied to clipboard" if copied else "Done")
        if not self.popup.isActiveWindow():
            QApplication.alert(self.popup)  # flash the taskbar button
            if copied:
                self.tray.showMessage("Transcript copied", text[:120], QSystemTrayIcon.NoIcon, 2500)

    # ---------- recording ----------
    def load_model(self):
        name = self.config["whisper_model"]
        if name == self.model_name:
            return
        self.model_name = name
        self.model_ready.clear()

        def work():
            try:
                from faster_whisper import WhisperModel

                model = WhisperModel(str(model_folder(name, offline=True)), device="cpu",
                                     compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
                self.bus.put(("ready", model))
            except Exception as error:
                self.bus.put(("load_failed", str(error)))

        Thread(target=work, daemon=True).start()

    def toggle(self):
        if self.state == "ready":
            self.start_recording()
        elif self.state == "recording":
            self.stop_recording()

    def start_recording(self):
        self.chunks = []
        if self.use_deepgram():
            def check():
                self.deepgram.warm_up()
                if not self.deepgram.reachable:
                    self.load_model()  # loads while you are still talking
            Thread(target=check, daemon=True).start()
        else:
            self.load_model()
        try:
            import sounddevice as sd

            try:
                sd.check_input_settings(channels=1, dtype="float32", samplerate=SAMPLE_RATE)
                rate = SAMPLE_RATE
            except sd.PortAudioError:
                rate = int(sd.query_devices(kind="input")["default_samplerate"])

            def capture(data, _frames, _time, _status):
                samples = data[:, 0].copy()
                self.chunks.append(samples)
                self.level = float((samples ** 2).mean() ** 0.5)

            self.stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32", callback=capture)
            self.stream.start()
        except Exception as error:
            if self.stream is not None:
                self.stream.close(ignore_errors=True)
                self.stream = None
            self.set_state("ready", "Microphone unavailable")
            QMessageBox.critical(None, "SayKey", str(error))
            return
        self.started = monotonic()
        self.set_state("recording", "0:00")

    def stop_recording(self, discard=False):
        stream, self.stream = self.stream, None
        rate = round(stream.samplerate)
        stream.close(ignore_errors=True)
        chunks, self.chunks = self.chunks, []
        if discard:
            self.set_state("ready", "Recording discarded")
            return
        self.set_state("processing", "Transcribing…")
        language = LANGUAGES[self.config["language"]]
        Thread(target=self.run_transcription, args=(chunks, rate, language), daemon=True).start()

    def run_transcription(self, chunks, rate, language):
        import numpy as np

        try:
            samples = np.concatenate(chunks) if chunks else np.zeros(0, "float32")
            if len(samples) < rate // 4:
                self.bus.put(("transcript", ""))
                return
            if self.use_deepgram():
                try:
                    if not self.deepgram.reachable:
                        raise ConnectionError("Deepgram unreachable")
                    text = self.deepgram.transcribe(self.config["deepgram_key"], samples, rate, language)
                    self.bus.put(("deepgram_up", None))
                    self.bus.put(("transcript", text))
                    return
                except Exception:
                    self.bus.put(("deepgram_down", None))
            self.load_model()  # no-op if already loaded or loading
            self.model_ready.wait(60)
            if self.model is None:
                raise RuntimeError("Offline Whisper is not installed. Use Download offline Whisper model in the tray menu.")
            self.bus.put(("transcript", transcribe(self.model, samples, rate, language)))
        except Exception as error:
            self.bus.put(("transcribe_failed", str(error)))

    def copy(self):
        text = self.text()
        if text and self.state == "ready":
            QApplication.clipboard().setText(text)
            self.popup.title.setText("Copied to clipboard")
            QTimer.singleShot(500, lambda: self.state == "ready" and self.popup.hide())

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
