import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"  # the default: only this computer
NETWORK_HOST = "0.0.0.0"  # home network mode only, see network_password()
MIN_PASSWORD = 10
# Removed before judging what is left of a password: these add nothing against guessing.
GUESSABLE = ("password", "swingdesk", "qwerty", "letmein", "welcome", "trading", "1234567890", "123456789",
             "12345678", "123456", "1234")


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


def weak_password(password):
    """Why this password is too easy to guess, or None."""
    rest = password.lower()
    for word in GUESSABLE:
        rest = rest.replace(word, "")
    if len(password) < MIN_PASSWORD:
        return f"it is shorter than {MIN_PASSWORD} characters"
    if len(password) > 200:
        return "it is longer than 200 characters"
    if len(set(password)) < 5:
        return "it repeats the same few characters"
    if password.isdigit():
        return "it is only digits"
    if len(rest) < 6:
        return "it is built from very common words or number runs"
    return None


def network_password(env=None):
    """The password if home network mode is on, None if it is off. Stops the app on anything unclear or unsafe."""
    env = os.environ if env is None else env
    flag = env.get("SWINGDESK_NETWORK", "").strip().lower()
    if flag in ("", "0", "no", "false", "off"):
        return None
    if flag not in ("1", "yes", "true", "on"):
        raise SystemExit(f"SWINGDESK_NETWORK must be 1 (home network) or 0 (this computer only), not {flag!r}.")
    password = env.get("SWINGDESK_PASSWORD", "")
    problem = "none is set" if not password else weak_password(password)
    if problem:
        raise SystemExit(
            f"Home network mode needs a stronger password: {problem}.\n"
            "Add a line to the .env file next to start.py, then start again. Use three or four unrelated words:\n"
            "  SWINGDESK_PASSWORD=choose-your-own-words-here\n"
            "Or set SWINGDESK_NETWORK=0 to use Swingdesk on this computer only.")
    return password


load_env()
PORT = port(os.environ.get("SWINGDESK_PORT"))
DATA_DIR = Path(os.environ.get("SWINGDESK_DATA") or ROOT / "data")
