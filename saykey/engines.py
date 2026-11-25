"""Speech-to-text engines: Deepgram over HTTPS, faster-whisper offline."""
import http.client
import io
import json
from pathlib import Path
from threading import Lock
import wave

SAMPLE_RATE = 16_000


def resample(samples, rate):
    if rate == SAMPLE_RATE:
        return samples

    from av import AudioFrame, AudioResampler
    import numpy as np

    frame = AudioFrame.from_ndarray(samples.reshape(1, -1), format="flt", layout="mono")
    frame.sample_rate = rate
    converter = AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    frames = converter.resample(frame) + converter.resample(None)
    return np.concatenate([item.to_ndarray().ravel() for item in frames])


def transcribe(model, samples, rate, language):
    if len(samples) < rate // 4:
        return ""

    segments, _ = model.transcribe(
        resample(samples, rate),
        language=language,
        beam_size=3,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return "".join(segment.text for segment in segments).strip()


def model_folder(model_name, offline):
    from faster_whisper.utils import download_model

    folder = Path(download_model(model_name, local_files_only=offline))
    required = ("config.json", "model.bin", "tokenizer.json")
    if not all((folder / name).is_file() for name in required):
        raise FileNotFoundError(f"Whisper {model_name} files are incomplete.")
    return folder


def wav_bytes(samples, rate):
    import numpy as np

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


class DeepgramError(RuntimeError):
    """A Deepgram error that is safe to display without provider response data."""


def deepgram_http_error(status):
    if status in (401, 403):
        message = "Check the Deepgram API key and its permissions."
    elif status in (402, 429):
        message = "Check Deepgram usage limits or billing."
    elif status >= 500:
        message = "Deepgram is temporarily unavailable."
    else:
        message = "Deepgram declined the transcription request."
    return DeepgramError(f"{message} (HTTP {status})")


class Deepgram:
    """One kept-alive HTTPS connection, warmed up when recording starts so the upload is quick."""

    HOST = "api.deepgram.com"

    def __init__(self):
        self.connection = None
        self.reachable = True
        self.lock = Lock()

    def warm_up(self):
        with self.lock:
            try:
                self.connect()
                self.reachable = True
            except (OSError, http.client.HTTPException):
                self.close()
                self.reachable = False
            return self.reachable

    def connect(self):
        if self.connection is None:
            self.connection = http.client.HTTPSConnection(self.HOST, timeout=4)
        if self.connection.sock is None:
            self.connection.timeout = 4
            self.connection.connect()

    def close(self):
        connection, self.connection = self.connection, None
        if connection is not None:
            connection.close()

    def transcribe(self, key, samples, rate, language):
        params = "model=nova-3&smart_format=true&punctuate=true"
        params += f"&language={language}" if language else "&detect_language=true"
        body = wav_bytes(samples, rate)
        headers = {"Authorization": f"Token {key}", "Content-Type": "audio/wav"}
        with self.lock:
            # Only retry connection establishment. After sending a POST, the provider
            # may have accepted the audio even when no response reaches SayKey.
            for attempt in range(2):
                try:
                    self.connect()
                    break
                except (OSError, http.client.HTTPException):
                    self.close()
                    if attempt:
                        raise DeepgramError("Could not connect to Deepgram.") from None
            timeout = 10 + len(samples) / rate / 4
            try:
                self.connection.timeout = timeout
                self.connection.sock.settimeout(timeout)
                self.connection.request("POST", f"/v1/listen?{params}", body, headers)
                response = self.connection.getresponse()
                if response.status != 200:
                    self.close()
                    raise deepgram_http_error(response.status)
                data = response.read()
            except (OSError, http.client.HTTPException) as error:
                self.close()
                message = ("Deepgram took too long to respond." if isinstance(error, TimeoutError)
                           else "Deepgram's connection was interrupted.")
                raise DeepgramError(message) from None
        try:
            return json.loads(data)["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise DeepgramError("Deepgram returned an unreadable transcript.") from None
