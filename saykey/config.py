"""User settings, stored outside the repo in %APPDATA%/SayKey/config.json."""
import base64
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

LANGUAGES = {"English": "en", "Bulgarian": "bg", "Auto-detect": None}
WHISPER_MODELS = {"small": "small · more accurate", "base": "base · fastest"}
ENGINES = {"auto": "Deepgram with Whisper fallback", "whisper": "Local transcription (Whisper)"}
CONFIG_PATH = Path(os.environ.get("APPDATA", Path.home())) / "SayKey" / "config.json"
DEFAULTS = {"deepgram_key": "", "engine": "auto", "language": "English",
            "whisper_model": "small", "auto_copy": True, "chatgpt_cleanup": False,
            "popup_motion": True}
CHOICES = {"engine": ENGINES, "language": LANGUAGES, "whisper_model": WHISPER_MODELS}
PROTECTED_KEY = "deepgram_key_dpapi"


def _validated_config(values):
    config = DEFAULTS.copy()
    if not isinstance(values, dict):
        return config
    for name, default in DEFAULTS.items():
        value = values.get(name)
        if type(value) is type(default) and (name not in CHOICES or value in CHOICES[name]):
            config[name] = value
    return config


def _protect_key(data, *, encrypt):
    # Import lazily because the account store uses CONFIG_PATH from this module.
    from .accounts import AccountError, _dpapi

    try:
        return _dpapi(data, encrypt=encrypt)
    except AccountError as error:
        raise OSError("Windows could not access the protected Deepgram API key.") from error


def load_config():
    try:
        values = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        values = {}
    config = _validated_config(values)
    if isinstance(values, dict) and PROTECTED_KEY in values:
        config["deepgram_key"] = ""
        protected = values[PROTECTED_KEY]
        if isinstance(protected, str) and protected:
            try:
                blob = base64.b64decode(protected, validate=True)
            except ValueError:
                return config
            try:
                config["deepgram_key"] = _protect_key(blob, encrypt=False).decode("utf-8")
            except (OSError, ValueError):
                # Carry only the ciphertext so an unrelated settings save cannot erase it.
                config[PROTECTED_KEY] = protected
    return config


def effective_deepgram_key(config):
    """Read the runtime override without copying it into persistent settings."""
    return os.environ.get("DEEPGRAM_API_KEY", config["deepgram_key"])


def save_config(config):
    values = _validated_config(config)
    key = values.pop("deepgram_key")
    if key:
        protected = _protect_key(key.encode("utf-8"), encrypt=True)
        values[PROTECTED_KEY] = base64.b64encode(protected).decode("ascii")
    elif PROTECTED_KEY in config:
        values[PROTECTED_KEY] = config[PROTECTED_KEY]

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG_PATH.parent,
                                prefix=".config-", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            json.dump(values, file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(CONFIG_PATH)
        if key:
            config.pop(PROTECTED_KEY, None)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
