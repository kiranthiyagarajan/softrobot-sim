"""
SoftRobot Sim - desktop-style UI in your browser.

    python app.py                 # opens http://localhost:8765
    python app.py --port 9000 --no-browser
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import threading
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from softrobot_sim.server_api import Session, ROOT, validation_summary

UI = ROOT / "ui"
SESSION = Session()
STATIC_ROOTS = {"results": ROOT / "results", "test_data": ROOT / "test_data",
                "validation": ROOT / "validation", "docs": ROOT / "docs"}
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


class Handler(BaseHTTPRequestHandler):
    server_version = "SoftRobotSim/1.0"

    def log_message(self, fmt, *args):     # keep the terminal quiet (polling)
        pass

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
        data = path.read_bytes()
        self.send_response(200)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() in (".md", ".csv", ".toml", ".txt"):
            ctype = "text/plain; charset=utf-8"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------ GET
    def do_GET(self):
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
            if p == "/api/study":
                return self._json(SESSION.study_info())
            if p == "/api/validation":
                return self._json(validation_summary())
        except Exception as e:  # noqa
            return self._err(e)
        # static
        parts = [x for x in p.split("/") if x]
        if parts and parts[0] in STATIC_ROOTS:
            base = STATIC_ROOTS[parts[0]].resolve()
            f = (base / "/".join(parts[1:])).resolve()
            if base in f.parents:
                return self._file(f)
            return self.send_error(403)
        f = (UI / ("index.html" if p in ("/", "") else p.lstrip("/"))).resolve()
        if UI.resolve() in f.parents:
            return self._file(f)
        self.send_error(404)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        p = urlparse(self.path).path
        try:
            if p == "/api/upload":
                name = self.headers.get("X-Filename", "upload.bin")
                from urllib.parse import unquote
                return self._json(SESSION.upload(unquote(name), self._body()))
            d = json.loads(self._body() or b"{}")
            if p == "/api/load":
                return self._json(SESSION.load(d["path"]))
            if p == "/api/run":
                return self._json(SESSION.run(d.get("max_load"), d.get("steps")))
            if p == "/api/config":
                return self._json(SESSION.save_config(d.get("text"), d.get("patch")))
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
        except Exception as e:  # noqa
            return self._err(e)
        self.send_error(404)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    url = f"http://localhost:{a.port}/"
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
