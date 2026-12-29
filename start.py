#!/usr/bin/env python3
"""One command to run Swingdesk: python3 start.py  (add --no-browser to skip opening a tab)."""
import hashlib
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def bootstrap():
    if sys.version_info < (3, 12):
        sys.exit("Swingdesk needs Python 3.12 or newer: https://www.python.org/downloads/")
    req = ROOT / "requirements.txt"
    stamp, digest = VENV / ".installed", hashlib.sha256(req.read_bytes()).hexdigest()
    if not (PY.exists() and stamp.exists() and stamp.read_text() == digest):
        print("Installing dependencies (first run or after an update)...", flush=True)
        if not PY.exists():
            subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
        if subprocess.call([str(PY), "-m", "pip", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
            subprocess.check_call([str(PY), "-m", "ensurepip"])
        subprocess.check_call([str(PY), "-m", "pip", "install", "-q", "-r", str(req)])
        stamp.write_text(digest)


def open_when_ready(url):
    for _ in range(120):
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + "/api/health", timeout=1)
            webbrowser.open(url)
            return
        except OSError:
            time.sleep(0.5)


def main():
    if Path(sys.prefix).resolve() != VENV.resolve():
        bootstrap()
        try:
            sys.exit(subprocess.call([str(PY), str(ROOT / "start.py"), *sys.argv[1:]], cwd=ROOT))
        except KeyboardInterrupt:
            sys.exit(0)
    import uvicorn
    from app.config import HOST, PORT
    url = f"http://{HOST}:{PORT}"
    print(f"Swingdesk: {url}  (Ctrl+C to stop)", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run("app.main:create_app", factory=True, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
