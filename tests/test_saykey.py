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

    def __init__(self, outcomes):
        self.outcomes, self.requests, self.timeout = outcomes, [], None

    def request(self, method, path, body, headers):
        self.requests.append((method, path, headers))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        self.response = outcome

    def getresponse(self):
        return self.response

    def close(self):
        pass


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

    def test_retries_once_when_kept_alive_socket_was_closed(self):
        stale = FakeConnection([http.client.RemoteDisconnected("closed")])
        fresh = FakeConnection([FakeResponse(200, transcript("ok"))])
        self.assertEqual(self.run_with(stale, fresh), "ok")

    def test_gives_up_after_second_network_failure(self):
        with self.assertRaises(OSError):
            self.run_with(FakeConnection([OSError("down")]), FakeConnection([OSError("down")]))

    def test_http_error_raises_without_retry(self):
        connection = FakeConnection([FakeResponse(401, {"err": "bad key"})])
        with self.assertRaisesRegex(RuntimeError, "401"):
            self.run_with(connection)

    def test_failed_warm_up_marks_unreachable(self):
        client = engines.Deepgram()
        broken = mock.Mock()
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
        self.assertEqual(loaded["language"], "Bulgarian")
        self.assertEqual(loaded["engine"], "auto")
        self.assertEqual(loaded["deepgram_key"], "from-env")

    def test_broken_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text("{not json")
            with mock.patch.object(config, "CONFIG_PATH", path), mock.patch.dict(os.environ, clear=False) as env:
                env.pop("DEEPGRAM_API_KEY", None)
                self.assertEqual(config.load_config(), config.DEFAULTS)


class SaveTests(unittest.TestCase):
    def test_each_save_creates_a_new_utf8_file(self):
        with tempfile.TemporaryDirectory() as folder:
            first = winapi.save_transcript("Здравей", Path(folder))
            second = winapi.save_transcript("again", Path(folder))
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_text(encoding="utf-8"), "Здравей\n")


if __name__ == "__main__":
    unittest.main()
