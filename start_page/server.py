"""One start page for all sites in /Users/dc/geha.

Run:
    python3 /Users/dc/geha/start_page/server.py
Then open:
    http://127.0.0.1:8550

Only this Mac can open it. The sites and their start commands are in sites.json.
Start runs only those commands, and only when nothing uses the site's port.
Stop ends only a program that uses the site's port and runs from /Users/dc/geha.
Output of started sites goes to logs/.
After a change in sites.json: run `python3 /Users/dc/geha/start_page/server.py readme`
to regenerate README.md, then restart this page.
"""
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", 8550))
SITES = json.loads(Path(os.environ.get("SITES", HERE / "sites.json")).read_text(encoding="utf-8"))
OWN = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
LOCK, STARTED = threading.Lock(), {}


def state(site):
    """up: answers; broken: something holds the port but gives no proper answer; down: nothing on the port."""
    found = "down"
    for host in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((host, site["port"]), 1).close()
        except OSError:
            continue
        found = "broken"
        c = http.client.HTTPConnection(host, site["port"], timeout=5)
        try:
            c.request("GET", site.get("check", "/"))
            if c.getresponse().status < 500:
                return "up"
        except (OSError, http.client.HTTPException):
            pass
        finally:
            c.close()
    return found


def status():
    with ThreadPoolExecutor(min(16, max(1, len(SITES)))) as pool:
        return dict(zip((s["id"] for s in SITES), pool.map(state, SITES)))


def start(site):
    with LOCK:
        old = STARTED.get(site["id"])
        if old and old.poll() is None:
            return "It is already starting."
        if state(site) != "down":
            return f"Port {site['port']} is already in use."
        (HERE / "logs").mkdir(exist_ok=True)
        with open(HERE / "logs" / f"{site['id']}.log", "ab") as log:
            STARTED[site["id"]] = subprocess.Popen(
                ["/bin/zsh", "-c", site["start"]],
                cwd=HERE.parent,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                env={k: v for k, v in os.environ.items() if k not in ("PORT", "SITES")},
            )
    return ""


def run(*command):
    return subprocess.run(command, capture_output=True, text=True).stdout


def listeners(port):
    return [int(p) for p in run("lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN").split()]


def ours(pid):
    """True when the program runs from this repo, so Stop can't end another project's program on the same port."""
    root = str(HERE.parent)
    folder = next((x[1:] for x in run("lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn").splitlines() if x[:1] == "n"), "")
    if folder == root or folder.startswith(root + "/"):
        return True
    # Other projects can borrow this repo's Python, so .venv paths don't count.
    words = run("ps", "-ww", "-o", "command=", "-p", str(pid)).split()
    return any(w.startswith(root + "/") and not w.startswith(root + "/.venv/") for w in words)


def stop(site):
    with LOCK:
        pids = listeners(site["port"])
        if not pids:
            return "It is not running."
        if os.getpid() in pids or not all(ours(p) for p in pids):
            return f"Port {site['port']} is used by a program from another folder, so it was not stopped."
        # Ask politely first. A server with an open page can wait forever, so force it after 6 seconds.
        for sign, seconds in ((signal.SIGTERM, 6), (signal.SIGKILL, 3)):
            for pid in pids:
                try:
                    os.kill(pid, sign)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    return "This Mac did not allow it to be stopped."
            end = time.time() + seconds
            while time.time() < end:
                time.sleep(0.2)
                left = listeners(site["port"])
                if not left:
                    return ""
            pids = [p for p in left if ours(p)]
        return "It did not stop."


def readme():
    out = [
        "# GEHA sites",
        "",
        "Every server and frontend in `/Users/dc/geha`: address, what it's for, and start command. "
        "Written from `sites.json` by `python3 /Users/dc/geha/start_page/server.py readme`; change `sites.json`, not this file.",
        "",
        "## Start page",
        "",
        f"http://127.0.0.1:{PORT} shows which of these sites are running.",
        "",
        "```bash",
        "python3 /Users/dc/geha/start_page/server.py",
        "```",
        "",
    ]
    group = ""
    for s in SITES:
        if s["group"] != group:
            group = s["group"]
            out += [f"## {group}", ""]
        out += [
            f"### {s['name']}",
            "",
            f"- Address: {s.get('url') or 'port ' + str(s['port']) + ', no page to open'}",
        ]
        out += [f"- {n}: {u}" for n, u in s.get("links", {}).items()]
        out += [f"- What it's for: {s['about']}", f"- Folder: {s['folder']}"]
        if "note" in s:
            out += [f"- Note: {s['note']}"]
        out += ["", "```bash", s["start"], "```", ""]
    out += [
        "## Stopping a site",
        "",
        "Press Stop on the start page, press Ctrl+C in its Terminal window, or run this with the site's port:",
        "",
        "```bash",
        "kill $(lsof -ti tcp:PORT -sTCP:LISTEN)",
        "```",
        "",
    ]
    (HERE / "README.md").write_text("\n".join(out), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, kind="application/json", code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in {
            "Content-Type": kind + "; charset=utf-8",
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
        }.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") not in OWN:
            return self.send({"error": "local only"}, code=403)
        if self.path == "/":
            return self.send((HERE / "index.html").read_bytes(), "text/html")
        if self.path == "/sites":
            return self.send(SITES)
        if self.path == "/status":
            return self.send(status())
        self.send({"error": "not found"}, code=404)

    def do_POST(self):
        if self.headers.get("Host") not in OWN or self.headers.get("Origin") not in {
            "http://" + h for h in OWN
        }:
            return self.send({"error": "local only"}, code=403)
        site = next(
            (s for s in SITES if self.path in ("/start/" + s["id"], "/stop/" + s["id"]) and s.get("button", True)),
            None,
        )
        if not site:
            return self.send({"error": "not found"}, code=404)
        error = stop(site) if self.path.startswith("/stop/") else start(site)
        self.send({"error": error}, code=409 if error else 200)


if __name__ == "__main__":
    if sys.argv[1:] == ["readme"]:
        readme()
        sys.exit()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(
            f"Port {PORT} is in use. The start page may already be running: open http://127.0.0.1:{PORT}"
        )
    print(f"GEHA Start page: http://127.0.0.1:{PORT}   (Ctrl+C stops it)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
