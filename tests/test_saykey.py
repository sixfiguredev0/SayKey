"""Run with: python -m unittest"""
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import wave

import numpy as np

from saykey import config, engines, winapi


class FakeResponse:
    def __init__(self, status, payload):
        self.status, self._body = status, json.dumps(payload).encode()

    def read(self):
        return self._body


class FakeConnection:
    """Scripted HTTPSConnection: each request pops the next outcome."""

    def __init__(self, outcomes, connect_error=None):
        self.outcomes, self.requests, self.timeout = outcomes, [], None
        self.connect_error = connect_error
        self.sock = None

    def connect(self):
        if self.connect_error:
            raise self.connect_error
        self.sock = mock.Mock()

    def request(self, method, path, body, headers):
        self.requests.append((method, path, headers))
        outcome = self.outcomes.pop(0)
        self.response = outcome

    def getresponse(self):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def close(self):
        self.sock = None


def transcript(text):
    return {"results": {"channels": [{"alternatives": [{"transcript": text}]}]}}


class WavTests(unittest.TestCase):
    def test_round_trip_keeps_rate_and_clips(self):
        samples = np.array([0.0, 0.5, -0.5, 2.0, -2.0], dtype=np.float32)
        with wave.open(io.BytesIO(engines.wav_bytes(samples, 44_100))) as file:
            self.assertEqual((file.getnchannels(), file.getsampwidth(), file.getframerate()), (1, 2, 44_100))
            pcm = np.frombuffer(file.readframes(5), "<i2")
        self.assertEqual(pcm.tolist(), [0, 16383, -16383, 32767, -32767])


class DeepgramTests(unittest.TestCase):
    samples = np.zeros(16_000, dtype=np.float32)

    def run_with(self, *connections, language="en"):
        client = engines.Deepgram()
        with mock.patch.object(http.client, "HTTPSConnection", side_effect=list(connections)):
            return client.transcribe("KEY", self.samples, 16_000, language)

    def test_sends_language_and_parses_transcript(self):
        connection = FakeConnection([FakeResponse(200, transcript(" Hello there. "))])
        self.assertEqual(self.run_with(connection), "Hello there.")
        method, path, headers = connection.requests[0]
        self.assertEqual(method, "POST")
        self.assertIn("model=nova-3", path)
        self.assertIn("language=en", path)
        self.assertEqual(headers["Authorization"], "Token KEY")

    def test_auto_language_uses_detection(self):
        connection = FakeConnection([FakeResponse(200, transcript("hi"))])
        self.run_with(connection, language=None)
        self.assertIn("detect_language=true", connection.requests[0][1])

    def test_retries_once_before_sending_audio(self):
        failed = FakeConnection([], connect_error=OSError("cannot connect"))
        fresh = FakeConnection([FakeResponse(200, transcript("ok"))])
        self.assertEqual(self.run_with(failed, fresh), "ok")
        self.assertFalse(failed.requests)
        self.assertEqual(len(fresh.requests), 1)

    def test_gives_up_after_second_network_failure(self):
        with self.assertRaisesRegex(engines.DeepgramError, "connect"):
            self.run_with(FakeConnection([], connect_error=OSError("down")),
                          FakeConnection([], connect_error=OSError("down")))

    def test_does_not_resend_after_response_is_lost(self):
        stale = FakeConnection([http.client.RemoteDisconnected("closed")])
        with self.assertRaisesRegex(engines.DeepgramError, "interrupted"):
            self.run_with(stale)
        self.assertEqual(len(stale.requests), 1)

    def test_transcription_timeout_is_applied_to_warmed_socket(self):
        connection = FakeConnection([FakeResponse(200, transcript("ok"))])
        client = engines.Deepgram()
        with mock.patch.object(http.client, "HTTPSConnection", return_value=connection):
            client.warm_up()
            sock = connection.sock
            self.assertEqual(client.transcribe("KEY", self.samples, 16_000, "en"), "ok")
        sock.settimeout.assert_called_once_with(10.25)

    def test_http_error_raises_without_retry(self):
        connection = FakeConnection([FakeResponse(401, {"err": "bad key"})])
        with self.assertRaisesRegex(engines.DeepgramError, "Check the Deepgram API key.*401"):
            self.run_with(connection)

    def test_failed_warm_up_marks_unreachable(self):
        client = engines.Deepgram()
        broken = mock.Mock(sock=None)
        broken.connect.side_effect = OSError("no network")
        with mock.patch.object(http.client, "HTTPSConnection", return_value=broken):
            client.warm_up()
        self.assertFalse(client.reachable)


class ConfigTests(unittest.TestCase):
    def test_defaults_file_values_and_env_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"language": "Bulgarian", "deepgram_key": "from-file"}))
            with mock.patch.object(config, "CONFIG_PATH", path), \
                    mock.patch.dict(os.environ, {"DEEPGRAM_API_KEY": "from-env"}):
                loaded = config.load_config()
                self.assertEqual(config.effective_deepgram_key(loaded), "from-env")
        self.assertEqual(loaded["language"], "Bulgarian")
        self.assertEqual(loaded["engine"], "auto")
        self.assertEqual(loaded["deepgram_key"], "from-file")

    def test_broken_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text("{not json")
            with mock.patch.object(config, "CONFIG_PATH", path), mock.patch.dict(os.environ, clear=False) as env:
                env.pop("DEEPGRAM_API_KEY", None)
                self.assertEqual(config.load_config(), config.DEFAULTS)

    def test_invalid_settings_fall_back_individually(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            with mock.patch.object(config, "CONFIG_PATH", path):
                for content in ("null", "[]", "42"):
                    with self.subTest(content=content):
                        path.write_text(content, encoding="utf-8")
                        self.assertEqual(config.load_config(), config.DEFAULTS)
                path.write_text(json.dumps({
                    "language": "Unknown", "engine": [], "whisper_model": None,
                    "popup_motion": "false", "auto_copy": False, "chatgpt_cleanup": 1,
                }), encoding="utf-8")
                self.assertEqual(config.load_config(), {**config.DEFAULTS, "auto_copy": False})

    def test_save_migrates_legacy_key_without_writing_env_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"deepgram_key": "legacy-example-key"}), encoding="utf-8")
            with mock.patch.object(config, "CONFIG_PATH", path), \
                    mock.patch.dict(os.environ, {"DEEPGRAM_API_KEY": "environment-example-key"}) as env:
                loaded = config.load_config()
                loaded["auto_copy"] = False
                config.save_config(loaded)
                saved = path.read_text(encoding="utf-8")
                self.assertNotIn("legacy-example-key", saved)
                self.assertNotIn("environment-example-key", saved)
                self.assertNotIn("deepgram_key", json.loads(saved))
                self.assertIn(config.PROTECTED_KEY, json.loads(saved))
                self.assertEqual(config.effective_deepgram_key(config.load_config()), "environment-example-key")
                env.pop("DEEPGRAM_API_KEY")
                reloaded = config.load_config()
                self.assertEqual(config.effective_deepgram_key(reloaded), "legacy-example-key")
                self.assertFalse(reloaded["auto_copy"])
                reloaded["deepgram_key"] = ""
                config.save_config(reloaded)
                self.assertNotIn(config.PROTECTED_KEY, json.loads(path.read_text(encoding="utf-8")))

    def test_saving_without_a_key_does_not_persist_the_environment_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            with mock.patch.object(config, "CONFIG_PATH", path), \
                    mock.patch.dict(os.environ, {"DEEPGRAM_API_KEY": "environment-example-key"}):
                config.save_config(config.load_config())
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.assertNotIn(config.PROTECTED_KEY, saved)
                self.assertNotIn("deepgram_key", saved)

    def test_preserves_unreadable_ciphertext_until_key_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            with mock.patch.object(config, "CONFIG_PATH", path):
                config.save_config({**config.DEFAULTS, "deepgram_key": "old-example-key"})
                original = json.loads(path.read_text(encoding="utf-8"))[config.PROTECTED_KEY]
                with mock.patch.object(config, "_protect_key", side_effect=OSError("DPAPI unavailable")):
                    loaded = config.load_config()
                    self.assertEqual(loaded["deepgram_key"], "")
                    loaded["auto_copy"] = False
                    config.save_config(loaded)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[config.PROTECTED_KEY], original)
                self.assertEqual(config.load_config()["deepgram_key"], "old-example-key")

                loaded["deepgram_key"] = "new-example-key"
                config.save_config(loaded)
                self.assertEqual(config.load_config()["deepgram_key"], "new-example-key")
                loaded["deepgram_key"] = ""
                config.save_config(loaded)
                self.assertNotIn(config.PROTECTED_KEY, json.loads(path.read_text(encoding="utf-8")))

    def test_failed_atomic_replace_preserves_original_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            previous = '{"language": "Bulgarian"}'
            path.write_text(previous, encoding="utf-8")
            with mock.patch.object(config, "CONFIG_PATH", path), \
                    mock.patch.object(Path, "replace", side_effect=PermissionError("file locked")):
                with self.assertRaises(PermissionError):
                    config.save_config(config.DEFAULTS)
            self.assertEqual(path.read_text(encoding="utf-8"), previous)
            self.assertEqual(list(path.parent.iterdir()), [path])


class SaveTests(unittest.TestCase):
    def test_each_save_creates_a_new_utf8_file(self):
        with tempfile.TemporaryDirectory() as folder:
            first = winapi.save_transcript("Здравей", Path(folder))
            second = winapi.save_transcript("again", Path(folder))
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_text(encoding="utf-8"), "Здравей\n")


if __name__ == "__main__":
    unittest.main()
