"""
"A new version is available" notice for the desktop downloads.

Once per start, in the background, the app asks GitHub for the latest release of this project (an
anonymous request to api.github.com; nothing about the user or their files is sent). If it is newer,
the UI shows a link to the download page. Nothing is downloaded or installed automatically.
Only for the installed app (exe / .app / AppImage / pip); a source checkout updates with git.
Turn it off with the environment variable SOFTROBOT_SIM_NO_UPDATE_CHECK=1.
"""
from __future__ import annotations

import json
import os
import re
import threading
import urllib.request

from softrobot_sim import __version__, paths

REPO = "kiranthiyagarajan/softrobot-sim"
RELEASES = f"https://github.com/{REPO}/releases/latest"
_state = {"current": __version__, "latest": None, "newer": False, "url": RELEASES, "checked": False}
_lock = threading.Lock()
_started = False


def enabled() -> bool:
    return paths.MODE != "source" and not os.environ.get("SOFTROBOT_SIM_NO_UPDATE_CHECK")


def _ver(s: str):
    """'v0.4' -> (0, 4, 0): compare release numbers, padded so that 0.4 == 0.4.0."""
    n = [int(x) for x in re.findall(r"\d+", s)[:3]]
    return tuple(n + [0] * (3 - len(n)))


def _check():
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                     headers={"User-Agent": f"SoftRobotSim/{__version__}",
                                              "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=6) as r:
            d = json.loads(r.read().decode("utf-8"))
        tag = str(d.get("tag_name") or "")
        url = str(d.get("html_url") or "")
        if not url.startswith(f"https://github.com/{REPO}/"):   # only ever link to this project
            url = RELEASES
        with _lock:
            _state.update(latest=tag.lstrip("v") or None, url=url,
                          newer=bool(re.search(r"\d", tag)) and _ver(tag) > _ver(__version__))
    except Exception:  # noqa - offline, rate-limited, no release yet: say nothing
        pass
    finally:
        with _lock:
            _state["checked"] = True


def status() -> dict:
    """Current knowledge; starts the background check on first use."""
    global _started
    on = enabled()
    with _lock:
        start = on and not _started
        _started = _started or start
        snapshot = {**_state, "enabled": on}
    if start:
        threading.Thread(target=_check, daemon=True).start()
    return snapshot
