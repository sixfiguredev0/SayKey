import os
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from saykey import config, ui


class PopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.application = QApplication.instance() or QApplication([])
        cls.application.setQuitOnLastWindowClosed(False)
        ui.ICONS.update(idle=ui.make_icon(ui.SKY), live=ui.make_icon(ui.RED))

    def setUp(self):
        self.accounts = mock.Mock(active_id=None)
        self.accounts.profiles.return_value = []
        self.clipboard = self.application.clipboard()
        self.clipboard.setText("previous clipboard")
        patches = (
            mock.patch.object(ui, "load_config", return_value=config.DEFAULTS.copy()),
            mock.patch.object(ui, "AccountStore", return_value=self.accounts),
            mock.patch.object(ui, "Thread"),
            mock.patch.object(ui, "windows_motion_enabled", return_value=False),
            mock.patch.object(ui, "autostart_enabled", return_value=False),
            mock.patch.object(ui.Popup, "apply_glass"),
            mock.patch.object(ui.QSystemTrayIcon, "show"),
            mock.patch.object(ui.QSystemTrayIcon, "showMessage"),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.app = ui.SayKey()
        self.popup = self.app.popup
        self.editor = self.popup.editor
        self.addCleanup(self.popup.hide)
        self.addCleanup(self.popup.clear_preview)

    def open_editor(self, text, select=False):
        self.popup.show()
        self.editor.setFocus()
        self.editor.setPlainText(text)
        if select:
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
            self.editor.setTextCursor(cursor)
        self.application.processEvents()
        self.assertTrue(self.popup.isVisible())

    def test_copy_button_uses_full_edited_text_and_hides_immediately(self):
        self.open_editor("edited text", select=True)
        self.popup.copy.click()
        self.assertEqual(self.clipboard.text(), "edited text")
        self.assertFalse(self.popup.isVisible())

    def test_keyboard_copy_uses_selection_or_full_text_and_hides(self):
        for selected, expected in ((True, "edited"), (False, "edited text")):
            with self.subTest(selected=selected):
                self.open_editor("edited text", select=selected)
                QTest.keyClick(self.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual(self.clipboard.text(), expected)
                self.assertFalse(self.popup.isVisible())

    def test_context_menu_copy_uses_selection_or_full_text_and_hides(self):
        for selected, expected in ((True, "edited"), (False, "edited text")):
            with self.subTest(selected=selected):
                self.open_editor("edited text", select=selected)
                menu = self.popup.editor_menu()
                copy = next(action for action in menu.actions() if action.objectName() == "edit-copy")
                self.assertTrue(copy.isEnabled())
                copy.trigger()
                self.assertEqual(self.clipboard.text(), expected)
                self.assertFalse(self.popup.isVisible())
                menu.deleteLater()

    def test_auto_copy_keeps_popup_open(self):
        self.open_editor("")
        self.app.finish("new transcript")
        self.assertEqual(self.editor.toPlainText(), "new transcript")
        self.assertEqual(self.clipboard.text(), "new transcript")
        self.assertTrue(self.popup.isVisible())

    def test_copy_dismisses_with_animation_and_can_be_reopened_during_fade(self):
        with mock.patch.object(ui, "windows_motion_enabled", return_value=True):
            self.open_editor("edited text")
            self.popup.copy.click()
            self.assertEqual(self.clipboard.text(), "edited text")
            self.assertFalse(self.popup.isVisible())
            self.assertTrue(self.popup.fade_preview.isVisible())
            self.assertTrue(self.popup.fade_preview.windowFlags() & Qt.WindowDoesNotAcceptFocus)
            self.assertTrue(self.popup.fade_preview.windowFlags() & Qt.WindowTransparentForInput)
            self.app.show()
            QTest.qWait(180)
            self.assertTrue(self.popup.isVisible())
            self.assertFalse(self.popup.fade_preview.isVisible())
            self.popup.copy.click()
            QTest.qWait(180)
            self.assertFalse(self.popup.fade_preview.isVisible())

    def test_motion_preference_is_updated_at_dismissal(self):
        with mock.patch.object(ui, "windows_motion_enabled", return_value=True) as motion:
            self.app.show()
            self.assertTrue(self.app.animate_popup())
            motion.return_value = False
            self.popup.dismiss()
            self.assertFalse(self.popup.isVisible())
            self.assertFalse(self.popup.fade_preview.isVisible())

    def test_copy_restores_previous_foreground_after_hiding_editor(self):
        self.open_editor("edited text")
        self.popup.previous_window = 123
        with mock.patch.object(ui, "foreground_window", side_effect=[int(self.popup.winId()), 456]), \
                mock.patch.object(ui, "activate_window") as activate:
            activate.side_effect = lambda _: self.assertFalse(self.popup.isVisible())
            self.popup.copy.click()
        activate.assert_called_once_with(123)

    def test_popup_geometry_stays_inside_small_work_area(self):
        for area in (QRect(0, 0, 480, 320), QRect(0, 0, 640, 200), QRect(-480, -320, 480, 320),
                     QRect(0, 0, 320, 200), QRect(0, 0, 240, 200)):
            with self.subTest(area=area):
                self.popup.fit_to_screen(area)
                self.popup.show()
                self.popup.original.show()
                self.application.processEvents()
                self.assertTrue(area.contains(self.popup.geometry()), self.popup.geometry())
                self.assertTrue(self.popup.rect().contains(self.popup.copy.geometry()))

    def test_auto_copy_notification_contains_no_transcript_preview(self):
        with mock.patch.object(self.popup, "isActiveWindow", return_value=False):
            self.app.finish("private transcript")
        self.assertEqual(self.clipboard.text(), "private transcript")
        notification = ui.QSystemTrayIcon.showMessage.call_args.args
        self.assertEqual(notification[0], "Transcript copied")
        self.assertNotIn("private transcript", notification[1])

    def test_account_refresh_error_clears_without_replacing_action_status(self):
        self.accounts.profiles.side_effect = ui.AccountError("Temporary error")
        self.app.show_settings()
        settings = self.app.settings
        self.addCleanup(settings.close)
        settings.navigation.button(2).click()
        settings.show_status(settings.account_status, "Action result")
        self.assertTrue(settings.account_refresh_error.isVisible())
        self.accounts.profiles.side_effect = None
        self.accounts.profiles.return_value = [SimpleNamespace(id="one", label="Personal", authorized=False)]
        self.accounts.active_id = "one"
        settings.refresh_accounts(prefer_active=True)
        self.assertFalse(settings.account_refresh_error.isVisible())
        self.assertEqual(settings.account_status.text(), "Action result")
        self.assertEqual(settings.profile.currentText(), "Personal (active, sign-in required)")

    def test_settings_tray_action_navigates_and_applies_preferences(self):
        self.accounts.profiles.return_value = [SimpleNamespace(id="one", label="Personal", authorized=True)]
        self.accounts.active_id = "one"
        action = next(action for action in self.app.menu.actions() if action.text() == "Settings…")
        action.trigger()
        settings = self.app.settings
        self.addCleanup(settings.close)
        self.assertTrue(settings.isVisible())
        self.assertEqual(settings.pages.currentIndex(), 0)
        with mock.patch.object(ui, "save_config") as save:
            settings.motion.click()
            self.assertFalse(self.app.config["popup_motion"])
            settings.navigation.button(1).click()
            self.assertEqual(settings.pages.currentIndex(), 1)
            settings.engine.setCurrentIndex(settings.engine.findData("whisper"))
            self.assertEqual(self.app.config["engine"], "whisper")
            settings.navigation.button(2).click()
            self.assertEqual(settings.pages.currentIndex(), 2)
            self.assertEqual(settings.profile.currentText(), "Personal (active)")
            settings.cleanup.click()
            self.assertTrue(self.app.config["chatgpt_cleanup"])
        self.assertEqual(save.call_count, 3)

    def test_empty_and_busy_copy_leave_clipboard_alone(self):
        self.open_editor("")
        QTest.keyClick(self.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.clipboard.text(), "previous clipboard")
        self.assertTrue(self.popup.isVisible())
        self.open_editor("previous transcript", select=True)
        self.app.set_state("processing", "Processing")
        QTest.keyClick(self.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.clipboard.text(), "previous clipboard")
        self.assertTrue(self.popup.isVisible())

    def test_late_cleanup_result_leaves_original_in_editor_and_clipboard(self):
        self.open_editor("")
        self.app.recording_account = "first-account"
        self.app.on_transcript("original transcript")
        attempt = self.app.pending_cleanup
        self.app.cleanup_timed_out()
        self.app.complete_cleanup(attempt, "late polished text", "")
        self.assertEqual(self.editor.toPlainText(), "original transcript")
        self.assertEqual(self.clipboard.text(), "original transcript")
        self.assertTrue(self.popup.isVisible())

    def test_deepgram_failure_passes_same_recording_to_local_whisper(self):
        self.app.deepgram = mock.Mock(reachable=True)
        self.app.deepgram.transcribe.side_effect = ui.DeepgramError("Could not connect to Deepgram.")
        load = ui.ModelLoad("small", model=object())
        load.ready.set()
        samples = np.zeros(16_000, dtype=np.float32)
        capture = ui.AudioCapture(ui.TranscriptionOptions("placeholder", "small", "bg"), 16_000, [samples])

        with mock.patch.object(self.app, "load_model", return_value=load), \
                mock.patch.object(self.app.bus, "put") as emit, \
                mock.patch.object(ui, "transcribe", return_value="Whisper transcript") as whisper:
            self.app.run_transcription(capture)

        key, cloud_samples, cloud_rate, cloud_language = self.app.deepgram.transcribe.call_args.args
        model, local_samples, local_rate, local_language = whisper.call_args.args
        self.assertEqual((key, cloud_rate, cloud_language), ("placeholder", 16_000, "bg"))
        self.assertEqual((model, local_rate, local_language), (load.model, 16_000, "bg"))
        self.assertIs(cloud_samples, local_samples)
        self.assertEqual(emit.call_args_list, [
            mock.call(("deepgram_down", "Could not connect to Deepgram.")),
            mock.call(("transcript", "Whisper transcript")),
        ])

    def test_active_account_is_pinned_at_start_of_each_recording(self):
        self.open_editor("")
        self.app.config["chatgpt_cleanup"] = True
        self.accounts.profiles.return_value = [
            SimpleNamespace(id="first", label="First", authorized=True),
            SimpleNamespace(id="second", label="Second", authorized=True),
        ]
        self.accounts.access_token.side_effect = lambda account_id, **_: f"token-{account_id}"
        self.accounts.active_id = "first"
        stream = mock.Mock(samplerate=16_000)
        with mock.patch("sounddevice.InputStream", return_value=stream), \
                mock.patch("sounddevice.check_input_settings"), \
                mock.patch.object(ui, "cleanup_transcript", side_effect=["First polished.", "Second polished."]) as clean:
            self.app.start_recording()
            self.accounts.active_id = "second"
            self.app.stop_recording()
            self.app.on_transcript("first raw")
            ui.Thread.call_args.kwargs["target"]()
            self.application.processEvents()
            self.assertEqual(self.editor.toPlainText(), "First polished.")
            self.assertTrue(self.popup.original.isVisible())
            self.popup.original.click()
            self.assertEqual(self.editor.toPlainText(), "first raw")

            self.app.start_recording()
            self.app.stop_recording()
            self.app.on_transcript("second raw")
            ui.Thread.call_args.kwargs["target"]()
            self.application.processEvents()
            self.assertEqual(self.editor.toPlainText(), "Second polished.")
        self.assertEqual([call.args for call in self.accounts.access_token.call_args_list],
                         [("first",), ("second",)])
        self.assertEqual([call.args for call in clean.call_args_list],
                         [("first raw", "token-first"), ("second raw", "token-second")])
