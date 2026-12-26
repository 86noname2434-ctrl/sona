"""Launch Sona server and open as a standalone desktop app window."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).parent
DATA_DIR = ROOT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# pythonw.exe has sys.stdout/sys.stderr = None; redirect to log so uvicorn never crashes
if sys.stdout is None:
    sys.stdout = open(DATA_DIR / "sona.log", "a", encoding="utf-8", buffering=1)
if sys.stderr is None:
    sys.stderr = open(DATA_DIR / "sona.log", "a", encoding="utf-8", buffering=1)

import uvicorn


def _find_browser_app_exe() -> str | None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def _is_port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except Exception:
        return False


def _open_window(local_url: str) -> None:
    exe = _find_browser_app_exe()
    if exe:
        subprocess.Popen([exe, f"--app={local_url}", "--window-size=1180,780"])
    else:
        webbrowser.open(local_url)


def main() -> None:
    if not (ROOT_DIR / "sona.ico").exists():
        from generate_icons import main as ensure_icons
        ensure_icons()

    port = int(os.environ.get("SONA_PORT", "8765"))
    local_url = f"http://127.0.0.1:{port}"

    # If Sona server is already running, check if code was updated since it started; if so, restart it
    if _is_port_open("127.0.0.1", port):
        needs_restart = False
        try:
            import json
            import urllib.request
            with urllib.request.urlopen(f"{local_url}/api/version", timeout=1.5) as r:
                info = json.loads(r.read().decode("utf-8"))
                old_pid = int(info.get("pid") or 0)
        except Exception:
            # Older server without /api/version -> force restart by killing listener on port
            needs_restart = True
            old_pid = 0

        if needs_restart:
            try:
                out = subprocess.check_output(["netstat", "-ano"], text=True, stderr=subprocess.DEVNULL)
                for line in out.splitlines():
                    if f":{port} " in line and "LISTENING" in line:
                        pid = line.strip().split()[-1]
                        if pid.isdigit() and int(pid) != os.getpid():
                            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
                time.sleep(0.6)
            except Exception:
                pass
        else:
            if "--no-browser" not in sys.argv:
                _open_window(local_url)
            return

    def _delayed_open() -> None:
        for _ in range(30):
            if _is_port_open("127.0.0.1", port):
                break
            time.sleep(0.2)
        _open_window(local_url)

    if "--no-browser" not in sys.argv:
        threading.Thread(target=_delayed_open, daemon=True).start()

    uvicorn.run("server:app", host="0.0.0.0", port=port, log_level="warning")


if __name__ == "__main__":
    main()
