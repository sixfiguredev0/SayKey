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
                if self.connection is None:
                    self.connection = http.client.HTTPSConnection(self.HOST, timeout=4)
                    self.connection.connect()
                self.reachable = True
            except OSError:  # no network: the recording goes straight to Whisper
                self.connection = None
                self.reachable = False

    def transcribe(self, key, samples, rate, language):
        params = "model=nova-3&smart_format=true&punctuate=true"
        params += f"&language={language}" if language else "&detect_language=true"
        body = wav_bytes(samples, rate)
        headers = {"Authorization": f"Token {key}", "Content-Type": "audio/wav"}
        with self.lock:
            for attempt in range(2):  # a kept-alive socket may have been closed by the server
                try:
                    if self.connection is None:
                        self.connection = http.client.HTTPSConnection(self.HOST, timeout=4)
                    self.connection.timeout = 10 + len(samples) / rate / 4
                    self.connection.request("POST", f"/v1/listen?{params}", body, headers)
                    response = self.connection.getresponse()
                    data = response.read()
                    break
                except (OSError, http.client.HTTPException):
                    if self.connection is not None:
                        self.connection.close()
                    self.connection = None
                    if attempt:
                        raise
        if response.status != 200:
            raise RuntimeError(f"Deepgram error {response.status}: {data[:200].decode(errors='replace')}")
        return json.loads(data)["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
