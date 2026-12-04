"""
Run a command in CI and, if it fails, repeat its last lines as a GitHub error annotation.

Workflow logs can only be read when signed in to GitHub; annotations are public (and shown on the run
page), so a failure can be diagnosed from the run summary or the API alone.

    python packaging/ci_run.py "title" command arg ...
"""
import collections
import re
import subprocess
import sys

# PyInstaller's "WARNING: Library not found ..." lines are harmless and can be hundreds long; GitHub cuts
# an annotation at a few KB, so they would push the real error out of it.
NOISE = re.compile(r"^\d+ (WARNING|INFO): ")
LIMIT = 3500


def _esc(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main() -> int:
    title, cmd = sys.argv[1], sys.argv[2:]
    tail = collections.deque(maxlen=40)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", bufsize=1)
    for line in p.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        if not NOISE.match(line):
            tail.append(line.rstrip())
    rc = p.wait()
    if rc:
        t = _esc(title).replace(":", "%3A").replace(",", "%2C")
        print(f"::error title={t} (exit {rc})::" + _esc("\n".join(tail)[-LIMIT:]))
    return rc


if __name__ == "__main__":
    sys.exit(main())
