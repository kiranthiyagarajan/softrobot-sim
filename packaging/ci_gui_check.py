"""
CI check that a built desktop app really starts: launch it, wait until its server reports that the
native window is open (/api/ping -> "window": true), load and simulate an example through the inbox,
then close it. On failure, the app's output is repeated as a GitHub error annotation.

    python packaging/ci_gui_check.py <program> [args ...]
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

URL = "http://127.0.0.1:8765"


def get(path, data=None, timeout=3):
    req = urllib.request.Request(URL + path, data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def stop(p):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:  # noqa
            p.terminate()
    try:
        p.wait(timeout=20)
    except Exception:  # noqa
        p.kill()


def fail(msg, log):
    tail = log[-6000:].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::error title=GUI check failed::{msg}%0A{tail}")
    return 1


def main():
    cmd = sys.argv[1:]
    out = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    kw = {"start_new_session": True} if os.name != "nt" else {}
    p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, **kw)
    t0, state = time.time(), None
    try:
        while time.time() - t0 < 180:
            if p.poll() is not None:
                break
            try:
                state = get("/api/ping")
                if state.get("window"):
                    break
            except Exception:  # noqa
                pass
            time.sleep(1)
        if not (state and state.get("window")):
            out.seek(0)
            return fail(f"window not reported open after {time.time() - t0:.0f} s "
                        f"(exit code {p.poll()}, ping {state})", out.read())
        print(f"window open after {time.time() - t0:.0f} s")
        get("/api/inbox", {"path": "designs/tdcr_notched_tpu95.toml", "source": "ci"})
        t1, s = time.time(), {}
        while time.time() - t1 < 300:
            try:
                s = get("/api/ping", timeout=10)
            except Exception:  # noqa  (busy simulating; ask again)
                time.sleep(2)
                continue
            job = s.get("job") or {}
            if ((s.get("model") or "").endswith("tdcr_notched_tpu95.toml")
                    and job.get("name") == "sweep" and job.get("state") == "done"):
                frames = len(get("/api/sweep").get("frames") or [])
                print(f"UI loaded and simulated the example in {time.time() - t1:.0f} s ({frames} frames)")
                return 0 if frames else fail("sweep returned no frames", "")
            time.sleep(1)
        out.seek(0)
        last = {k: s.get(k) for k in ("model", "job", "inbox", "served") if k in s}
        return fail(f"the window did not load/simulate the example in 300 s; last state {last}",
                    out.read())
    finally:
        stop(p)


if __name__ == "__main__":
    sys.exit(main())
