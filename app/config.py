import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"  # deliberately not configurable


def load_env(path=ROOT / ".env"):
    """Minimal KEY=VALUE reader. Real environment variables win."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env()
PORT = int(os.environ.get("SWINGDESK_PORT") or 8765)
DATA_DIR = Path(os.environ.get("SWINGDESK_DATA") or ROOT / "data")
