import sys
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
import sounddevice as sd

from saykey import ui


class ModelRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(
            config={"whisper_model": "small"}, model_load=None, model_lock=Lock(), bus=mock.Mock(),
        )
        self.whisper = mock.Mock(side_effect=lambda path, **_: path)
        self.folder = self.enterContext(mock.patch.object(ui, "model_folder", side_effect=lambda path, **_: path))
        self.thread = self.enterContext(mock.patch.object(ui, "Thread"))
        self.enterContext(mock.patch.dict(sys.modules, {
            "faster_whisper": SimpleNamespace(WhisperModel=self.whisper),
        }))

    def test_failed_load_can_retry_after_files_become_available(self):
        self.folder.side_effect = [FileNotFoundError(), "small"]
        failed = ui.SayKey.load_model(self.app)
        self.thread.call_args.kwargs["target"]()
        self.assertTrue(failed.failed and failed.ready.is_set())
        self.app.bus.put.assert_called_once_with(("model_load_failed", failed))

        retry = ui.SayKey.load_model(self.app)
        self.thread.call_args.kwargs["target"]()
        self.assertIsNot(retry, failed)
        self.assertIs(retry, self.app.model_load)
        self.assertEqual(retry.model, "small")
        self.assertTrue(retry.ready.is_set())

    def test_old_load_completion_cannot_replace_the_selected_model(self):
        old = ui.SayKey.load_model(self.app, "base")
        complete_old = self.thread.call_args.kwargs["target"]
        wanted = ui.SayKey.load_model(self.app, "small")
        self.thread.call_args.kwargs["target"]()
        complete_old()

        self.assertEqual(old.model, "base")
        self.assertIs(ui.SayKey.load_model(self.app, "small"), wanted)
        self.assertEqual(wanted.model, "small")
        self.assertEqual(self.thread.call_count, 2)


class CaptureRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(
            config={"engine": "whisper", "whisper_model": "small", "language": "Bulgarian"},
            state="ready", capture=None, stream=None, bus=mock.Mock(), tray=mock.Mock(),
            load_model=mock.Mock(), selected_cleanup_account=lambda: None, run_transcription=mock.Mock(),
        )
        self.app.set_state = lambda state, _: setattr(self.app, "state", state)
        self.app.stop_recording = lambda **kwargs: ui.SayKey.stop_recording(self.app, **kwargs)
        self.stream = mock.Mock(samplerate=16_000, active=True)
        self.input = self.enterContext(mock.patch.object(sd, "InputStream", return_value=self.stream))
        self.enterContext(mock.patch.object(sd, "check_input_settings"))
        self.thread = self.enterContext(mock.patch.object(ui, "Thread"))
        ui.SayKey.start_recording(self.app)
        self.receive = self.input.call_args.kwargs["callback"]
        self.finished = self.input.call_args.kwargs["finished_callback"]

    def receive_frames(self, count, overflow=False):
        self.receive(np.ones((count, 1), dtype=np.float32), count, None, SimpleNamespace(input_overflow=overflow))

    def test_recording_size_is_capped_and_the_captured_audio_is_transcribed(self):
        captured = self.app.capture
        with mock.patch.object(ui, "MAX_RECORDING_SECONDS", 1):
            with self.assertRaises(sd.CallbackStop):
                self.receive_frames(16_050)
        self.assertEqual(captured.frames, 16_000)
        self.assertTrue(captured.limit_reached)
        self.assertEqual(sum(chunk.size for chunk in captured.chunks), 16_000)
        self.finished()
        ui.SayKey.on_event(self.app, *self.app.bus.put.call_args.args[0])
        self.thread.assert_called_once_with(target=self.app.run_transcription, args=(captured,), daemon=True)
        self.stream.close.assert_called_once()
        self.assertEqual(self.app.state, "processing")

    def test_lost_microphone_keeps_the_partial_audio_and_original_options(self):
        captured = self.app.capture
        self.receive_frames(8_000, overflow=True)
        self.app.config.update(language="English", whisper_model="base")
        self.stream.active = False
        ui.SayKey.tick(self.app)
        self.assertTrue(captured.overflow)
        self.assertEqual(captured.options.language, "bg")
        self.assertEqual(captured.options.model_name, "small")
        self.thread.assert_called_once_with(target=self.app.run_transcription, args=(captured,), daemon=True)
        self.assertIn("stopped unexpectedly", self.app.tray.showMessage.call_args.args[1])
        self.finished()
        ui.SayKey.on_event(self.app, *self.app.bus.put.call_args.args[0])
        self.assertEqual(self.thread.call_count, 1)
