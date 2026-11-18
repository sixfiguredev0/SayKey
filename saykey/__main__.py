import argparse
import sys

from .config import DEFAULTS, WHISPER_MODELS
from .engines import model_folder


def main():
    parser = argparse.ArgumentParser(description="Dictation popup for Windows")
    parser.add_argument("--model", choices=tuple(WHISPER_MODELS), help="Whisper model for this run")
    parser.add_argument("--prepare", action="store_true", help="Download model files if needed")
    args = parser.parse_args()
    if args.prepare:
        name = args.model or DEFAULTS["whisper_model"]
        try:
            path = model_folder(name, offline=True)
        except OSError:
            path = model_folder(name, offline=False)
        print(f"Model available at {path}")
    else:
        from .ui import run_app  # Qt loads only for the app, not for --prepare

        sys.exit(run_app(args.model))


if __name__ == "__main__":
    main()
