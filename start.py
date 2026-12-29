#!/usr/bin/env python3
"""One command to run Swingdesk: python3 start.py  (add --no-browser to skip opening a tab)."""
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
OLDEST = (3, 12)


def venv_python(venv, windows=os.name == "nt"):
    """The interpreter inside a venv. Some Windows Pythons (MSYS2) use bin/ instead of Scripts/."""
    usual = ["Scripts/python.exe", "bin/python.exe"] if windows else ["bin/python"]
    for name in usual:
        if (venv / name).exists():
            return venv / name
    return venv / usual[0]


def run_step(args, problem):
    try:
        subprocess.check_call(args)
    except (subprocess.CalledProcessError, OSError):
        sys.exit("\n" + problem)


def bootstrap():
    version = "{}.{}".format(*sys.version_info[:2])
    req = ROOT / "requirements.txt"
    stamp, digest = VENV / ".installed", hashlib.sha256(req.read_bytes()).hexdigest()
    python = venv_python(VENV)
    # A venv copied from another computer, or left behind by a removed Python, no longer runs.
    works = python.exists() and subprocess.call([str(python), "-c", ""], stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL) == 0
    if works and stamp.exists() and stamp.read_text() == digest:
        return python
    print("Installing dependencies (first run or after an update)...", flush=True)
    if not works:
        clear = ["--clear"] if VENV.exists() else []
        run_step([sys.executable, "-m", "venv", *clear, str(VENV)],
                 "Could not create the .venv folder. On Debian or Ubuntu install the python3-venv package, "
                 "then run start.py again.")
        python = venv_python(VENV)
    if subprocess.call([str(python), "-m", "pip", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
        run_step([str(python), "-m", "ensurepip"], "Could not set up pip in .venv. Delete the .venv folder and try again.")
    run_step([str(python), "-m", "pip", "install", "-q", "-r", str(req)],
             "Could not install the dependencies; pip's own message is above.\n"
             "1. Check the internet connection, then run start.py again.\n"
             "2. If pip says no matching version was found, this Python (" + version + ") may not be supported yet "
             "or may be 32-bit. Install 64-bit Python 3.13 from https://www.python.org/downloads/ , delete the .venv "
             "folder and try again.")
    stamp.write_text(digest)
    return python


def local_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a system proxy


def port_state(host, port):
    """None if the port is free, "swingdesk" if Swingdesk already answers there, otherwise "other"."""
    try:
        with local_opener().open("http://127.0.0.1:{}/api/health".format(port), timeout=2) as reply:
            return "swingdesk" if json.load(reply).get("app") == "swingdesk" else "other"
    except urllib.error.HTTPError:
        return "other"
    except (OSError, ValueError, AttributeError):
        pass
    with socket.socket() as probe:
        if os.name != "nt":  # as the server does, so a just-closed Swingdesk does not count
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return "other"
    return None


def lan_addresses():
    """This computer's private IPv4 addresses, the one used for the local network first."""
    from app.security import HOME_NETWORKS, address
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 9))  # picks a route; nothing is sent
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    usable = []
    for text in found:
        ip = address(text)
        if ip and not (ip.is_loopback or ip.is_link_local) and any(ip in n for n in HOME_NETWORKS) and text not in usable:
            usable.append(text)
    return usable


def network_notes(port, addresses, hostname, windows=os.name == "nt"):
    lines = ["Home network mode is on. A password is needed on every device, including this one."]
    if addresses:
        lines.append("On your phone, on the same Wi-Fi, open:  http://{}:{}".format(addresses[0], port))
        lines += ["  or  http://{}:{}".format(a, port) for a in addresses[1:]]
    else:
        lines.append("No home network address was found. Connect this computer to the network and start again.")
    name = hostname.split(".")[0]
    lines.append("This may also work and survives address changes:  http://{}.local:{}".format(name, port))
    lines.append("Traffic is not encrypted. Use a private network you trust and never forward this port on the router.")
    if windows:
        lines.append("If Windows Firewall asks about Python, allow Private networks only. "
                     "If the phone cannot connect, check that the Wi-Fi is set to Private in Windows.")
    return lines


def open_when_ready(url):
    for _ in range(120):
        try:
            local_opener().open(url + "/api/health", timeout=1)
            webbrowser.open(url)
            return
        except OSError:
            time.sleep(0.5)


def main():
    if sys.version_info < OLDEST:
        sys.exit("Swingdesk needs Python {}.{} or newer; this is {}.{}. Get it from https://www.python.org/downloads/"
                 .format(*OLDEST, *sys.version_info[:2]))
    if Path(sys.prefix).resolve() != VENV.resolve():
        python = bootstrap()
        if os.name != "nt":  # replace this process, so stopping it stops the server
            os.chdir(ROOT)
            os.execv(str(python), [str(python), str(ROOT / "start.py"), *sys.argv[1:]])
        try:
            sys.exit(subprocess.call([str(python), str(ROOT / "start.py"), *sys.argv[1:]], cwd=ROOT))
        except KeyboardInterrupt:
            sys.exit(0)
    import uvicorn
    from app.config import HOST, NETWORK_HOST, PORT, network_password
    network = network_password() is not None  # stops here on a missing or weak password
    host = NETWORK_HOST if network else HOST
    url = "http://{}:{}".format(HOST, PORT)
    browser = "--no-browser" not in sys.argv
    state = port_state(host, PORT)
    if state == "swingdesk":
        print("Swingdesk is already running at {}\nTo apply an update or a changed .env, first stop it with Ctrl+C "
              "in its window.".format(url), flush=True)
        if browser:
            webbrowser.open(url)
        return
    if state:
        sys.exit("Port {} is used by another program. Add a line such as SWINGDESK_PORT={} to the .env file next to "
                 "start.py, then start again.".format(PORT, PORT + 1 if PORT < 65535 else 8765))
    print("Swingdesk: {}  (Ctrl+C to stop)".format(url), flush=True)
    if network:
        print("\n".join(network_notes(PORT, lan_addresses(), socket.gethostname())), flush=True)
    if browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    # proxy_headers off: who is asking is the real connection, never an X-Forwarded-For header.
    uvicorn.run("app.main:create_app", factory=True, host=host, port=PORT, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
