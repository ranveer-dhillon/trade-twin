import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"  # deliberately not configurable


def load_env(path=ROOT / ".env"):
    """Minimal KEY=VALUE reader. Real environment variables win."""
    if path.exists():
        # utf-8-sig: Windows editors may add a byte-order mark, which would corrupt the first key.
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def port(value):
    text = (value or "").strip() or "8765"
    if not (text.isascii() and text.isdigit() and 0 < int(text) < 65536):
        raise SystemExit(f"SWINGDESK_PORT must be a number from 1 to 65535, not {text!r}. Change it in .env or your environment.")
    return int(text)


load_env()
PORT = port(os.environ.get("SWINGDESK_PORT"))
DATA_DIR = Path(os.environ.get("SWINGDESK_DATA") or ROOT / "data")
