"""Local web control panel for plex_organizer.py.

Run this file. It starts a local server on 127.0.0.1 and opens the page
in your default browser. Nothing is shared outside this computer.
"""

import json
import os
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ANIME_DIR = os.path.dirname(APP_DIR)
ORGANIZER = os.path.join(APP_DIR, "plex_organizer.py")
PREVIEW_FILE = os.path.join(APP_DIR, "plex_preview.txt")
HTML_FILE = os.path.join(APP_DIR, "plex_web.html")

HOST = "127.0.0.1"
START_PORT = 8765
PORT_TRIES = 20

RUN_LOCK = threading.Lock()


def parse_preview():
    """Return the FROM/TO pairs from plex_preview.txt."""
    if not os.path.isfile(PREVIEW_FILE):
        return []
    with open(PREVIEW_FILE, "r", encoding="utf-8", errors="replace") as f:
        lines = [line.rstrip("\r\n") for line in f]
    entries = []
    current_from = None
    for line in lines:
        if line.startswith("FROM: "):
            current_from = line[len("FROM: "):]
        elif line.startswith("TO:") and current_from is not None:
            entries.append({"from": current_from, "to": line.split(":", 1)[1].strip()})
            current_from = None
    return entries


def get_state():
    entries = parse_preview()
    return {
        "preview_exists": os.path.isfile(PREVIEW_FILE),
        "preview_mtime": os.path.getmtime(PREVIEW_FILE) if os.path.isfile(PREVIEW_FILE) else None,
        "entries": entries,
        "count": len(entries),
        "folder": ANIME_DIR,
        "busy": RUN_LOCK.locked(),
    }


def run_organizer(answer):
    """Run plex_organizer.py and give it the answer to its final question."""
    cmd = [sys.executable, ORGANIZER]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            cmd,
            input=answer + "\n",
            cwd=ANIME_DIR,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1800,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": None, "output": "The organizer took too long and was stopped."}
    except Exception as exc:
        return {"ok": False, "code": None, "output": "Could not start the organizer: %s" % exc}

    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    tail = "\n".join(lines[-25:])
    if proc.stderr and proc.stderr.strip():
        tail += "\n\n" + "\n".join(proc.stderr.strip().splitlines()[-15:])
    return {"ok": proc.returncode == 0, "code": proc.returncode, "output": tail}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, content_type):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                with open(HTML_FILE, "r", encoding="utf-8") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, "plex_web.html is missing.", "text/plain; charset=utf-8")
        elif path == "/api/state":
            self._send_json(200, get_state())
        elif path == "/favicon.ico":
            self._send(204, "", "image/x-icon")
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)

        if path not in ("/api/preview", "/api/apply"):
            self._send_json(404, {"error": "Not found"})
            return

        if not RUN_LOCK.acquire(blocking=False):
            self._send_json(409, {"ok": False, "output": "The organizer is already running. Wait for it to finish."})
            return
        try:
            answer = "no" if path == "/api/preview" else "yes"
            result = run_organizer(answer)
            state = get_state()
            result["state"] = state
            self._send_json(200, result)
        finally:
            RUN_LOCK.release()


def main():
    open_browser = "--no-browser" not in sys.argv[1:]
    server = None
    last_error = None
    for port in range(START_PORT, START_PORT + PORT_TRIES):
        try:
            server = ThreadingHTTPServer((HOST, port), Handler)
            break
        except OSError as exc:
            last_error = exc
    if server is None:
        print("Could not start the local server: %s" % last_error)
        sys.exit(1)

    port = server.server_address[1]
    url = "http://%s:%d/" % (HOST, port)
    print("Plex Anime Organizer web panel is running at %s" % url)
    print("Press Ctrl+C to stop it.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
