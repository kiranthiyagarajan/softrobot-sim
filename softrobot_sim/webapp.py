"""
SoftRobot Sim - desktop app (native window; falls back to the browser if pywebview is missing).

    python app.py                 # opens the app window
    python app.py --browser       # use your web browser instead (http://localhost:8765)
    python app.py --port 9000 --no-browser       # server only
    python app.py --open examples/files/tdcr_tpu95.gcode.3mf     # load (and simulate) a file at start
    python app.py --watch "C:/Users/me/Documents/sliced"         # simulate every file sliced into a folder

Slicer integration (simulate every time you slice): see tools/slicer_postprocess.py.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from softrobot_sim import paths
from softrobot_sim.server_api import Session, validation_summary

paths.ensure_workspace()
UI = paths.UI
SESSION = Session()
STATIC_ROOTS = {"results": paths.RESULTS, "test_data": paths.TEST_DATA,
                "validation": paths.VALIDATION, "docs": paths.DOCS, "examples": paths.RES / "examples"}
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


LOOPBACK = {"localhost", "127.0.0.1", "::1"}
LAST_REQUEST = time.monotonic()            # when a window / browser tab last talked to the server
SERVED = 0                                 # UI files served (0 after a while: the window shows nothing)


class Handler(BaseHTTPRequestHandler):
    server_version = "SoftRobotSim/1.0"

    def log_message(self, fmt, *args):     # keep the terminal quiet (polling)
        pass

    def _allowed(self) -> bool:
        """Only this app's own pages, the slicer hook and the command line may use the server; web
        pages open in the user's browser may not. A page on another site that POSTs here sends its
        own Origin; a DNS-rebinding page reaches 127.0.0.1 under its own host name."""
        host = (self.headers.get("Host") or "").strip()
        if getattr(self.server, "loopback_only", True):
            name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            if name.strip("[]").lower() not in LOOPBACK:
                return False
        origin = self.headers.get("Origin")
        if origin and self.command != "GET":
            if origin == "null" or urlparse(origin).netloc.lower() != host.lower():
                return False
        return True

    # ------------------------------------------------------------ helpers
    def _json(self, obj, code=200):
        data = json.dumps(obj, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _err(self, e, code=400):
        self._json({"error": f"{type(e).__name__}: {e}" if isinstance(e, Exception) else str(e)}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _file(self, path: Path):
        if not path.is_file():
            self.send_error(404)
            return
        global SERVED
        data = path.read_bytes()
        SERVED += 1
        self.send_response(200)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() in (".md", ".csv", ".toml", ".txt"):
            ctype = "text/plain; charset=utf-8"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _markdown(self, path: Path, url_path, parts):
        """Documentation and reports as formatted pages (?raw=1 gives the Markdown text)."""
        from softrobot_sim import mdview
        doc = parts[0] in ("docs", "examples")
        cur = ("../examples/README.md" if parts[0] == "examples" else "/".join(parts[1:])) if doc else None
        data = mdview.render(path.read_text(encoding="utf-8", errors="replace"), nav_current=cur,
                             raw_link=url_path + "?raw=1").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------ GET
    def do_GET(self):
        global LAST_REQUEST
        if not self._allowed():
            return self.send_error(403)
        LAST_REQUEST = time.monotonic()
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        try:
            if p == "/api/files":
                return self._json(SESSION.list_files())
            if p == "/api/job":
                return self._json(SESSION.job_status(int(q.get("since", 0))))
            if p == "/api/model":
                return self._json(SESSION.model_info() if SESSION.model is not None else {})
            if p == "/api/sweep":
                return self._json(SESSION.sweep_payload() if SESSION.sweep is not None else {})
            if p == "/api/section":
                return self._json(SESSION.section(q.get("step", 0), q.get("s", 0)))
            if p == "/api/along":
                return self._json(SESSION.along(q.get("step", 0)))
            if p == "/api/materials":
                return self._json(SESSION.materials())
            if p == "/api/types":
                return self._json(SESSION.types())
            if p == "/api/tendons":
                return self._json(SESSION.tendon_editor(q.get("s")))
            if p == "/api/templates":
                return self._json(SESSION.templates())
            if p == "/api/study":
                return self._json(SESSION.study_info())
            if p == "/api/ping":
                return self._json({**SESSION.ping(), "served": SERVED})
            if p == "/api/validation":
                return self._json(validation_summary())
            if p == "/api/update":
                from softrobot_sim import updates
                return self._json(updates.status())
        except Exception as e:  # noqa
            return self._err(e)
        # static
        parts = [x for x in p.split("/") if x]
        if parts and parts[0] in STATIC_ROOTS:
            base = STATIC_ROOTS[parts[0]].resolve()
            f = (base / "/".join(parts[1:])).resolve()
            if base in f.parents:
                if f.suffix.lower() == ".md" and f.is_file() and "raw" not in q:
                    return self._markdown(f, p, parts)
                return self._file(f)
            return self.send_error(403)
        f = (UI / ("index.html" if p in ("/", "") else p.lstrip("/"))).resolve()
        if UI.resolve() in f.parents:
            return self._file(f)
        self.send_error(404)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        global LAST_REQUEST
        if not self._allowed():
            self._body()                       # read it, so the client gets the answer, not a reset
            return self.send_error(403)
        LAST_REQUEST = time.monotonic()
        p = urlparse(self.path).path
        try:
            if p == "/api/upload":
                name = self.headers.get("X-Filename", "upload.bin")
                from urllib.parse import unquote
                return self._json(SESSION.upload(unquote(name), self._body()))
            if p == "/api/packs/import":
                from urllib.parse import unquote
                name = unquote(self.headers.get("X-Filename", "pack.toml"))
                r = SESSION.packs_import(name, self._body())
                return self._json(r, 200 if r.get("ok") else 400)
            d = json.loads(self._body() or b"{}")
            if p == "/api/packs/export":
                return self._json(SESSION.packs_export(d))
            if p == "/api/packs/remove":
                return self._json(SESSION.packs_remove(d))
            if p == "/api/packs/import_path":
                r = SESSION.packs_import_path(d)
                return self._json(r, 200 if r.get("ok") else 400)
            if p == "/api/inbox":
                return self._json(SESSION.inbox_add(d["path"], d.get("source", "slicer")))
            if p == "/api/load":
                return self._json(SESSION.load(d["path"]))
            if p == "/api/run":
                return self._json(SESSION.run(d.get("max_load"), d.get("steps"), d.get("opts")))
            if p == "/api/creep":
                return self._json(SESSION.creep_run(d))
            if p == "/api/workspace":
                return self._json(SESSION.workspace_run(d))
            if p == "/api/design":
                return self._json(SESSION.design_run(d))
            if p == "/api/design/cancel":
                SESSION.cancel = True
                return self._json({"ok": True})
            if p == "/api/config":
                return self._json(SESSION.save_config(d.get("text"), d.get("patch")))
            if p == "/api/tendons":
                return self._json(SESSION.save_tendons(d))
            if p == "/api/new_design":
                return self._json(SESSION.new_design(d))
            if p.startswith("/api/calibrate/"):
                return self._json(SESSION.calibrate(p.rsplit("/", 1)[1], d))
            if p == "/api/study/run":
                return self._json(SESSION.study_run(d))
            if p == "/api/study/cancel":
                return self._json(SESSION.study_cancel())
            if p == "/api/study/load":
                return self._json(SESSION.study_load(d))
            if p == "/api/report":
                return self._json(SESSION.report())
            if p == "/api/export_stl":
                return self._json(SESSION.export_stl())
            if p == "/api/clientlog":
                print(f"UI: {str(d.get('msg', ''))[:500]}", flush=True)
                return self._json({"ok": True})
            if p == "/api/shortcut":
                from softrobot_sim import desktop
                return self._json({"created": desktop.create_shortcuts()})
        except Exception as e:  # noqa
            return self._err(e)
        self.send_error(404)


def watch_folder(folder, interval=1.5):
    """Import every sliced / mesh file that appears or changes in `folder` (polling, no dependencies)."""
    from softrobot_sim.loader import GEOMETRY_EXT
    folder = Path(folder)
    seen = {p: p.stat().st_mtime for p in folder.glob("*") if p.is_file()}
    pending = {}
    while True:
        threading.Event().wait(interval)
        try:
            for p in folder.glob("*"):
                if not p.is_file() or not p.name.lower().endswith(GEOMETRY_EXT):
                    continue
                st = p.stat()
                if seen.get(p) == st.st_mtime:
                    continue
                # wait until the slicer has finished writing (size unchanged over one interval)
                if pending.get(p) != st.st_size:
                    pending[p] = st.st_size
                    continue
                pending.pop(p, None)
                seen[p] = st.st_mtime
                SESSION.import_file(p, source=f"watched folder {folder.name}")
                print(f"Imported {p.name} from {folder}")
        except Exception as e:  # noqa
            print(f"watch: {e}")


class Server(ThreadingHTTPServer):
    """On Windows, SO_REUSEADDR lets a second program bind a port that is already in use, so a second
    copy of the app would silently share port 8765 with the first. Bind exclusively instead."""
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _our_app_at(port):
    """The running app's /api/ping answer if SoftRobot Sim is already serving on `port`, else None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8") or "{}")
            return d if "inbox" in d else None
    except Exception:  # noqa
        return None


def _serve_while_used(idle=6.0):
    """The app window was closed. A second window (started while this one was open, on macOS/Linux)
    or a browser tab may still be using this server: keep serving until nothing has asked for
    anything for `idle` seconds (the UI polls every 2 s while it is open)."""
    while time.monotonic() - LAST_REQUEST < idle:
        time.sleep(1.0)


def _quiet_console():
    """Under pythonw / the windowed exe there is no console: keep a log file instead."""
    if sys.stdout is None or sys.stderr is None:
        try:
            paths.WORK.mkdir(parents=True, exist_ok=True)
            log = open(paths.WORK / "app.log", "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or log
            sys.stderr = sys.stderr or log
        except Exception:  # noqa
            pass


def main(argv=None):
    _quiet_console()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--browser", action="store_true", help="open in the web browser instead of the app window")
    ap.add_argument("--no-browser", action="store_true", help="run the server only (no window)")
    ap.add_argument("--open", help="file to load and simulate when the UI opens")
    ap.add_argument("--watch", help="folder to watch for newly sliced files")
    ap.add_argument("--debug", action="store_true", help="app window with developer tools")
    a = ap.parse_args(argv)
    from softrobot_sim import desktop
    use_window = not a.browser and not a.no_browser
    if use_window and not desktop.available():
        print("pywebview is not installed (pip install pywebview): opening in the browser instead.")
        use_window = False

    try:
        if _our_app_at(a.port):                       # already running: reuse it
            raise OSError("in use")
        srv = Server((a.host, a.port), Handler)
    except OSError:
        running = _our_app_at(a.port)
        if running:                                   # already running: reuse it
            url = f"http://localhost:{a.port}/"
            if a.open:
                f = paths.resolve_input(a.open).resolve()
                try:
                    from softrobot_sim.slicer_hook import _post_json
                    if not f.is_file():
                        raise FileNotFoundError(f"no such file: {a.open}")
                    target = str(f)
                    if not any(r in f.parents for r in paths.ROOTS):    # outside: copy into uploads first
                        target = SESSION.import_file(f, source="command line")["path"]
                    _post_json(url + "api/inbox", {"path": target, "source": "command line"})
                except Exception as e:  # noqa
                    print(f"could not send {f.name} to the running app: {e}")
            print(f"SoftRobot Sim is already running at {url}")
            if use_window and running.get("window") and desktop.focus_window(running.get("pid")):
                return 0                              # brought its window to the front
            if use_window:
                desktop.open_window(url, debug=a.debug)
            elif not a.no_browser:
                webbrowser.open(url)
            return 0
        srv = Server((a.host, 0), Handler)            # port taken by something else
        print(f"Port {a.port} is in use; using port {srv.server_address[1]} "
              f"(the slicer hook needs --url http://127.0.0.1:{srv.server_address[1]})")
    port = srv.server_address[1]
    srv.loopback_only = a.host.strip("[]").lower() in LOOPBACK

    if a.open:
        try:
            f = paths.resolve_input(a.open).resolve()
            if not f.is_file():
                raise FileNotFoundError(f"no such file: {a.open}")
            if any(r in f.parents for r in paths.ROOTS):
                SESSION.inbox_add(str(f), "command line")
            else:
                SESSION.import_file(f, source="command line")
        except Exception as e:  # noqa - start anyway; the file just is not loaded
            print(f"--open: could not load {a.open}: {e}")
    if a.watch:
        if not Path(a.watch).is_dir():
            ap.error(f"--watch: not a folder: {a.watch}")
        threading.Thread(target=watch_folder, args=(a.watch,), daemon=True).start()
        print(f"Watching {a.watch} for sliced files")

    url = f"http://localhost:{port}/"
    if use_window:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"SoftRobot Sim running at {url} (close the window to quit)")
        try:
            desktop.open_window(url, debug=a.debug)
            _serve_while_used()
            srv.shutdown()
            return 0
        except Exception as e:  # noqa - e.g. Linux without GTK/Qt, Windows without WebView2
            print(f"Could not open the app window ({type(e).__name__}: {e}); using the browser instead.")
            webbrowser.open(url)
            try:
                threading.Event().wait()                  # keep serving until Ctrl+C
            except KeyboardInterrupt:
                pass
            return 0
    print(f"SoftRobot Sim running at {url}  (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
