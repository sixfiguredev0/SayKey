"""User settings, stored outside the repo in %APPDATA%/SayKey/config.json."""
import json
import os
from pathlib import Path

LANGUAGES = {"English": "en", "Bulgarian": "bg", "Auto-detect": None}
WHISPER_MODELS = {"small": "small · more accurate", "base": "base · fastest"}
CONFIG_PATH = Path(os.environ.get("APPDATA", Path.home())) / "SayKey" / "config.json"
DEFAULTS = {"deepgram_key": "", "engine": "auto", "language": "English",
            "whisper_model": "small", "auto_copy": True}


def load_config():
    config = dict(DEFAULTS)
    try:
        config.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    config["deepgram_key"] = os.environ.get("DEEPGRAM_API_KEY", config["deepgram_key"])
    return config


def save_config(config):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
