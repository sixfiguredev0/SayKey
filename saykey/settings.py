"""The tray-accessible SayKey settings window."""

from webbrowser import open as open_url

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .accounts import AccountError, USAGE_URL
from .config import ENGINES, LANGUAGES, WHISPER_MODELS
from .winapi import KEY_LABEL


class SettingsWindow(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.Window)
        self.owner = owner
        self.available_profiles = {}
        self.active_id = None
        self.setWindowTitle("SayKey Settings")
        self.resize(722, 448)
        self.setMinimumSize(670, 414)
        self.setObjectName("settings")
        self.setStyleSheet("""
            QWidget { color: #EEF2F7; font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 14px; }
            QWidget#settings { background: #121722; }
            QFrame#rail { background: #192131; border-right: 1px solid #2B374A; }
            QLabel#brand { font-size: 20px; font-weight: 600; }
            QLabel#pageTitle { font-size: 29px; font-weight: 600; }
            QLabel#detail { color: #A3ADBB; font-size: 13px; }
            QLabel#status { color: #9AD2FF; font-size: 13px; }
            QLabel#shortcut { color: #9AD2FF; font-family: 'Cascadia Mono', 'Consolas';
                              background: #192131; border: 1px solid #2B374A;
                              border-radius: 6px; padding: 6px 10px; }
            QFrame#divider { background: #2B374A; }
            QPushButton, QComboBox { background: #202B3D; border: 1px solid #34445B;
                                    border-radius: 7px; padding: 6px 11px; min-height: 23px; }
            QPushButton:hover, QComboBox:hover { background: #29374C; }
            QPushButton:focus, QComboBox:focus, QCheckBox:focus { border: 1px solid #7CC4FF; }
            QPushButton:disabled, QComboBox:disabled { color: #8290A4; background: #192131; }
            QPushButton#nav { background: transparent; text-align: left; border-color: transparent; }
            QPushButton#nav:hover { background: #202B3D; }
            QPushButton#nav:checked { background: #23374C; color: #A8D8FF; font-weight: 600; }
            QPushButton#nav:focus { border-color: #7CC4FF; }
            QComboBox QAbstractItemView { background: #202B3D; color: #EEF2F7;
                                         selection-background-color: #315271; }
            QCheckBox { spacing: 8px; padding: 3px; border: 1px solid transparent; }
        """)

        frame = QHBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        rail = QFrame(objectName="rail")
        rail.setFixedWidth(164)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(14, 22, 14, 18)
        nav.setSpacing(6)
        brand = QLabel("SayKey", objectName="brand")
        brand.setContentsMargins(10, 0, 0, 14)
        nav.addWidget(brand)
        frame.addWidget(rail)
        self.pages = QStackedWidget()
        frame.addWidget(self.pages, 1)
        self.navigation = QButtonGroup(self)
        self.navigation.idClicked.connect(self.pages.setCurrentIndex)
        for title, build in (("General", self.general_page), ("Transcription", self.transcription_page),
                             ("Accounts", self.accounts_page)):
            page = QWidget()
            content = QVBoxLayout(page)
            content.setContentsMargins(28, 22, 28, 22)
            content.setSpacing(12)
            content.addWidget(QLabel(title, objectName="pageTitle"))
            content.addSpacing(3)
            build(content)
            content.addStretch()
            index = self.pages.addWidget(page)
            button = QPushButton(title, objectName="nav", checkable=True)
            nav.addWidget(button)
            self.navigation.addButton(button, index)
        nav.addStretch()
        self.navigation.button(0).setChecked(True)
        self.sync_options()

    @staticmethod
    def row(layout, title, control, detail=""):
        row = QHBoxLayout()
        row.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(3)
        label = QLabel(title, textInteractionFlags=Qt.NoTextInteraction)
        label.setBuddy(control)
        control.setAccessibleName(title)
        text.addWidget(label)
        if detail:
            text.addWidget(QLabel(detail, objectName="detail", wordWrap=True))
        row.addLayout(text, 1)
        row.addWidget(control)
        layout.addLayout(row)
        rule = QFrame(objectName="divider")
        rule.setFixedHeight(1)
        layout.addWidget(rule)

    def checkbox(self, key):
        control = QCheckBox()
        control.toggled.connect(lambda value: self.owner.set_option(key, value))
        return control

    def combo(self, key, options):
        control = QComboBox()
        for value, label in options.items():
            control.addItem(label, value)
        control.currentIndexChanged.connect(
            lambda index: self.owner.set_option(key, control.itemData(index)))
        return control

    def general_page(self, layout):
        self.auto_copy = self.checkbox("auto_copy")
        self.motion = self.checkbox("popup_motion")
        self.autostart = QCheckBox()
        self.autostart.toggled.connect(self.owner.set_startup)
        self.row(layout, "Copy automatically", self.auto_copy,
                 "Copy finished transcripts and keep the popup open for review.")
        self.row(layout, "Popup animations", self.motion,
                 "Fade the dictation popup in and out when Windows allows motion.")
        self.row(layout, "Start with Windows", self.autostart)
        self.row(layout, "Dictation shortcut", QLabel(KEY_LABEL, objectName="shortcut"))

    def transcription_page(self, layout):
        self.engine = self.combo("engine", ENGINES)
        self.language = self.combo("language", {language: language for language in LANGUAGES})
        self.model = self.combo("whisper_model", WHISPER_MODELS)
        self.row(layout, "Speech engine", self.engine)
        self.row(layout, "Language", self.language)
        self.row(layout, "Offline model", self.model)
        self.key_button = QPushButton("Set API key…", clicked=lambda: self.owner.ask_key(self))
        self.row(layout, "Deepgram API key", self.key_button)
        self.download_button = QPushButton("Download model", clicked=self.owner.download_model)
        self.row(layout, "Offline model files", self.download_button)
        self.download_status = QLabel(objectName="status", wordWrap=True)
        self.download_status.hide()
        layout.addWidget(self.download_status)

    def accounts_page(self, layout):
        self.cleanup = self.checkbox("chatgpt_cleanup")
        self.row(layout, "Clean up transcripts with ChatGPT", self.cleanup,
                 "Send transcript text using the selected account’s plan.")
        self.profile = QComboBox()
        self.profile.setAccessibleName("Saved ChatGPT accounts")
        self.profile.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.profile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.profile.currentIndexChanged.connect(self.update_account_actions)
        layout.addWidget(self.profile)
        actions = QHBoxLayout()
        self.activate_account = QPushButton("Use this account", clicked=lambda: self.profile_action("select"))
        self.reconnect_account = QPushButton("Sign in again…", clicked=lambda: self.profile_action("sign_in"))
        self.sign_out = QPushButton("Sign out", clicked=lambda: self.profile_action("sign_out"))
        for button in (self.activate_account, self.reconnect_account, self.sign_out):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        actions = QHBoxLayout()
        self.add_account = QPushButton("Continue with ChatGPT…", clicked=lambda: self.owner.account_action("sign_in"))
        actions.addWidget(self.add_account)
        actions.addWidget(QPushButton("Manage usage", clicked=lambda: open_url(USAGE_URL)))
        actions.addStretch()
        layout.addLayout(actions)
        self.account_refresh_error = QLabel(objectName="status", wordWrap=True)
        self.account_refresh_error.hide()
        layout.addWidget(self.account_refresh_error)
        self.account_status = QLabel(objectName="status", wordWrap=True)
        self.account_status.hide()
        layout.addWidget(self.account_status)

    def sync_options(self):
        values = self.owner.config
        for control, checked in ((self.auto_copy, values["auto_copy"]), (self.motion, values["popup_motion"]),
                                 (self.cleanup, values["chatgpt_cleanup"]),
                                 (self.autostart, self.owner.startup_enabled())):
            with QSignalBlocker(control):
                control.setChecked(checked)
        for control, key in ((self.engine, "engine"), (self.language, "language"), (self.model, "whisper_model")):
            with QSignalBlocker(control):
                control.setCurrentIndex(control.findData(values[key]))
        self.key_button.setText("Change API key…" if values["deepgram_key"] else "Set API key…")

    def show_status(self, label, message):
        changed = label.text() != message
        label.setTextFormat(Qt.PlainText)
        label.setText(message)
        label.setVisible(bool(message))
        if changed and message and label.isVisible():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(label, message))

    def refresh_accounts(self, *, prefer_active=False):
        previous = self.profile.currentData()
        error_message = ""
        try:
            profiles = self.owner.accounts.profiles()
            self.active_id = self.owner.accounts.active_id
        except AccountError as error:
            profiles, self.active_id = [], None
            error_message = str(error)
        self.available_profiles = {profile.id: profile for profile in profiles}
        with QSignalBlocker(self.profile):
            self.profile.clear()
            for profile in profiles:
                states = []
                if profile.id == self.active_id:
                    states.append("active")
                if not profile.authorized:
                    states.append("sign-in required")
                suffix = f" ({', '.join(states)})" if states else ""
                self.profile.addItem(profile.label + suffix, profile.id)
            if not profiles:
                self.profile.addItem("No ChatGPT accounts connected")
            else:
                selected = self.active_id if prefer_active else previous or self.active_id
                self.profile.setCurrentIndex(max(0, self.profile.findData(selected)))
        self.profile.setEnabled(bool(profiles) and not self.owner.account_busy)
        self.update_account_actions()
        self.show_status(self.account_refresh_error, error_message)

    def update_account_actions(self):
        profile = self.available_profiles.get(self.profile.currentData())
        idle = not self.owner.account_busy
        self.add_account.setEnabled(idle)
        self.activate_account.setEnabled(bool(idle and profile and profile.authorized and profile.id != self.active_id))
        self.reconnect_account.setEnabled(bool(idle and profile))
        self.sign_out.setEnabled(bool(idle and profile))

    def profile_action(self, action):
        profile_id = self.profile.currentData()
        if profile_id:
            self.owner.account_action(action, profile_id)
