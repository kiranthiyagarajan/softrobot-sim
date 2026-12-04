"""
Progress of long tasks, reported from inside the simulator to whoever is watching.

Code with a loop reports how far it is::

    from . import progress
    for i, x in enumerate(items):
        ...
        progress.update((i + 1) / len(items), "Sweeping loads")

a loop whose items run their own reporting loops (a sweep per design candidate) gives each item
its own share with `each()`, and a step whose length is not known in advance (a fit that iterates
until it converges) runs as `stage(..., indeterminate=True)`: the bar then shows activity without a
percentage. A caller that runs several steps gives each one a share of the bar::

    with progress.stage(0.0, 0.4, "Reading toolpaths"):
        read_gcode(...)            # its own updates fill 0 .. 40 %
    with progress.stage(0.4, 1.0, "Building sections"):
        ...

Nothing is shown unless someone listens. The app's background jobs listen (the progress bar in the
window) and so does the command line (a bar on the terminal, see `terminal()`). The fraction only
ever moves forward while one listener is active, so nested or repeated stages never make the bar
jump back.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import threading
import time

_lock = threading.RLock()
_listener = None          # fn(fraction 0..1, label)
_owner = None             # thread that listens: reports from other threads (app requests) are ignored
_ranges = [(0.0, 1.0)]    # nested stage ranges, outermost first
_labels = [""]
_indet = [False]          # per stage: length unknown (inner updates are ignored)
_frac = 0.0
_last_emit = 0.0
_last_label = None


def _emit(force=False):
    global _last_emit, _last_label
    fn = _listener
    if fn is None:
        return
    now = time.monotonic()
    label = _labels[-1]
    if not force and label == _last_label and now - _last_emit < 0.1:
        return
    _last_emit, _last_label = now, label
    try:
        fn(None if _indet[-1] else _frac, label)
    except Exception:  # noqa  a broken listener must never stop a simulation
        pass


def update(fraction, label=None):
    """Report `fraction` (0..1) of the current stage done; `label` names what is happening."""
    global _frac
    if _listener is None or threading.get_ident() != _owner:
        return
    with _lock:
        if _indet[-1]:
            if label and label != _labels[-1]:
                _labels[-1] = label
                _emit(force=True)
            return
        lo, hi = _ranges[-1]
        f = lo + (hi - lo) * min(max(float(fraction), 0.0), 1.0)
        if label:
            _labels[-1] = label
        if f > _frac:
            _frac = f
        _emit(force=(bool(label) and label != _last_label) or fraction >= 1.0)


def step(i, n, label=None):
    """Report that i of n equal parts are done."""
    update(i / n if n else 1.0, label)


def items(seq, label=None):
    """Iterate over `seq`, reporting progress after each item."""
    seq = list(seq)
    n = len(seq)
    for i, x in enumerate(seq):
        yield x
        update((i + 1) / n, label)


def each(seq, label=None):
    """Iterate over `seq`; each item runs as its own equal stage of the bar, so reporting loops
    inside the item (a sweep per candidate) fill only that item's share. `label` is a string or
    a function (i, n) -> string."""
    seq = list(seq)
    n = len(seq)
    for i, x in enumerate(seq):
        with stage(i / n, (i + 1) / n, label(i, n) if callable(label) else label):
            yield x


@contextlib.contextmanager
def stage(lo, hi, label=None, indeterminate=False):
    """Run a block as the part lo..hi (fractions of the current stage) of the bar. With
    indeterminate=True the bar shows activity without a percentage and ignores inner updates."""
    global _frac
    if _listener is None or threading.get_ident() != _owner:
        yield
        return
    with _lock:
        a, b = _ranges[-1]
        b_abs = a + (b - a) * hi
        _ranges.append((a + (b - a) * lo, b_abs))
        _labels.append(label or _labels[-1])
        _indet.append(bool(indeterminate) or _indet[-1])
    if _indet[-1]:
        _emit(force=True)
    else:
        update(0.0, label)
    try:
        yield
    finally:
        with _lock:
            if len(_ranges) > 1:                 # (unless the listener ended inside this stage)
                if not _indet[-1]:
                    update(1.0)                  # the end of a stage is always shown
                _indet.pop()
                _ranges.pop()
                _labels.pop()
                if not _indet[-1] and b_abs > _frac:
                    _frac = b_abs                # (after an indeterminate stage)
                _emit(force=True)


@contextlib.contextmanager
def listen(fn):
    """Send progress to fn(fraction, label) while the block runs (one listener at a time)."""
    global _listener, _owner, _frac, _last_label
    with _lock:
        old = (_listener, _owner, list(_ranges), list(_labels), list(_indet), _frac)
        _listener, _owner, _frac, _last_label = fn, threading.get_ident(), 0.0, None
        _ranges[:] = [(0.0, 1.0)]
        _labels[:] = [""]
        _indet[:] = [False]
    try:
        yield
    finally:
        with _lock:
            _listener, _owner, r, lb, ind, _frac = old
            _ranges[:] = r
            _labels[:] = lb
            _indet[:] = ind


def active():
    return _listener is not None and threading.get_ident() == _owner


# ---------------------------------------------------------------------- terminal bar
def _fmt_time(s):
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


class _Bar:
    """A one-line bar on stderr that stays at the bottom while normal output scrolls above it."""

    WIDTH = 24

    def __init__(self, stream):
        self.stream = stream
        self.t0 = time.monotonic()
        self.frac = 0.0
        self.label = ""
        self.shown = False
        self.lock = threading.Lock()
        self.cols = 100
        try:
            self.cols = max(40, os.get_terminal_size(stream.fileno()).columns - 1)
        except (OSError, ValueError, AttributeError):
            pass

    def text(self):
        el = time.monotonic() - self.t0
        if self.frac is None:                                   # length unknown: a moving block
            k = int(el * 8) % (2 * self.WIDTH - 8)
            k = k if k < self.WIDTH - 4 else 2 * self.WIDTH - 8 - k
            bar = "-" * k + "####" + "-" * (self.WIDTH - 4 - k)
            return f"[{bar}]   ..  {_fmt_time(el)}  {self.label}"[:self.cols]
        n = int(round(self.frac * self.WIDTH))
        eta = ""
        if 0.03 < self.frac < 1.0 and el > 3:
            eta = f"  ~{_fmt_time(el / self.frac * (1 - self.frac))} left"
        line = f"[{'#' * n}{'-' * (self.WIDTH - n)}] {100 * self.frac:3.0f}%  {_fmt_time(el)}{eta}  {self.label}"
        return line[:self.cols]

    def draw(self):
        self.stream.write("\r" + self.text().ljust(self.cols) + "\r")
        self.stream.flush()
        self.shown = True

    def clear(self):
        if self.shown:
            self.stream.write("\r" + " " * self.cols + "\r")
            self.stream.flush()
            self.shown = False

    def __call__(self, frac, label):
        with self.lock:
            self.frac, self.label = frac, label or self.label
            self.draw()


class _Above(io.TextIOBase):
    """stdout wrapper: clears the bar before printing a line, then draws it again."""

    def __init__(self, out, bar):
        self.out, self.bar = out, bar

    def write(self, s):
        with self.bar.lock:
            self.bar.clear()
            n = self.out.write(s)
            if s.endswith("\n"):
                self.out.flush()
                self.bar.draw()
        return n

    def flush(self):
        self.out.flush()

    @property
    def encoding(self):
        return getattr(self.out, "encoding", "utf-8")

    def isatty(self):
        return self.out.isatty()

    def fileno(self):
        return self.out.fileno()


@contextlib.contextmanager
def terminal(enabled=None):
    """Show a progress bar on the terminal while the block runs. Off when stderr is not a terminal
    (output piped to a file or another program) or SOFTROBOT_SIM_NO_PROGRESS is set."""
    err = sys.stderr
    if enabled is None:
        enabled = (err is not None and hasattr(err, "isatty") and err.isatty()
                   and not os.environ.get("SOFTROBOT_SIM_NO_PROGRESS"))
    if not enabled:
        yield
        return
    bar = _Bar(err)
    old_out = sys.stdout
    sys.stdout = _Above(old_out, bar)
    try:
        with listen(bar):
            yield
    finally:
        sys.stdout = old_out
        with bar.lock:
            bar.clear()


def utf8_output():
    """Command-line tools: write UTF-8 when the output goes to a file or another program (Windows
    would use its ANSI code page there and fail on characters such as Greek letters or object names
    from the slicer). A terminal is left as it is."""
    for st in (sys.stdout, sys.stderr):
        try:
            if st is not None and not st.isatty() and hasattr(st, "reconfigure"):
                st.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError, AttributeError):
            pass
