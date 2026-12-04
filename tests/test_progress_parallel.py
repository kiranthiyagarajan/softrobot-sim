"""
Tests for progress reporting (progress.py: nested stages, the terminal bar, app jobs) and parallel
runs (parallel.py: results identical to one-by-one runs).

    python tests/test_progress_parallel.py        (or: python -m pytest tests)
"""
from __future__ import annotations

import contextlib
import io
import math
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(tempfile.mkdtemp(prefix="srs_progress_test_"))
os.environ["SOFTROBOT_SIM_HOME"] = str(HOME)
os.environ["SOFTROBOT_SIM_NO_UPDATE_CHECK"] = "1"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from softrobot_sim import progress as prog, parallel  # noqa: E402


def _quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def _numbers(events):
    return [f for f, _ in events if f is not None]


def test_nested_stages_only_move_forward():
    ev = []
    with prog.listen(lambda f, lb: ev.append((f, lb))):
        with prog.stage(0.0, 0.5, "first"):
            for i in range(10):
                prog.step(i + 1, 10)
                time.sleep(0.012)
        with prog.stage(0.5, 0.9):
            for x in prog.each(range(3), lambda i, n: f"item {i + 1} of {n}"):
                for k in range(5):                  # an inner loop that reports 0..1 on its own
                    prog.update((k + 1) / 5)
        with prog.stage(0.9, 1.0, "fit", indeterminate=True):
            prog.update(0.99, "ignored")            # length unknown: inner updates do not move the bar
    nums = _numbers(ev)
    assert nums == sorted(nums), nums
    assert abs(nums[-1] - 1.0) < 1e-12 and 0.45 < max(f for f, lb in ev if lb == "first") <= 0.5
    labels = {lb for _, lb in ev}
    assert {"first", "item 1 of 3", "item 3 of 3", "fit"} <= labels, labels
    assert any(f is None and lb == "fit" for f, lb in ev)            # indeterminate shown as None
    # each item filled only its own third of 0.5 .. 0.9
    it2 = [f for f, lb in ev if lb == "item 2 of 3" and f is not None]
    assert it2 and min(it2) >= 0.5 + 0.4 / 3 - 1e-9 and max(it2) <= 0.5 + 0.8 / 3 + 1e-9, it2
    # without a listener nothing is reported and nothing breaks
    prog.update(0.5, "nobody listens")
    with prog.stage(0, 1, "x"):
        pass


def test_terminal_bar_keeps_output_readable():
    err, out = io.StringIO(), io.StringIO()
    old_err, old_out = sys.stderr, sys.stdout
    sys.stderr, sys.stdout = err, out
    try:
        with prog.terminal(enabled=True):
            for i in range(4):
                print(f"line {i}")
                prog.update((i + 1) / 4, "Working")
                time.sleep(0.12)
    finally:
        sys.stderr, sys.stdout = old_err, old_out
    assert out.getvalue() == "line 0\nline 1\nline 2\nline 3\n", repr(out.getvalue())
    e = err.getvalue()
    assert "100%" in e and "Working" in e and e.endswith("\r"), repr(e[-200:])
    # not a terminal (output piped): no bar at all
    with prog.terminal():
        assert not prog.active()


def test_parallel_workspace_identical():
    from softrobot_sim.loader import build
    design = str(ROOT / "designs" / "tdcr3d_two_segment.toml")
    model = _quiet(build, design, verbose=False)[1]
    os.environ["SOFTROBOT_SIM_WORKERS"] = "1"
    try:
        serial = model.workspace(samples=16, payload_g=5.0, log=None,
                                 setup=(parallel.rebuild_model, (design, None, None)))
    finally:
        os.environ.pop("SOFTROBOT_SIM_WORKERS")
    ev = []
    with prog.listen(lambda f, lb: ev.append((f, lb))):
        par = model.workspace(samples=16, payload_g=5.0, log=None,
                              setup=(parallel.rebuild_model, (design, None, None)))
    assert any("cores" in lb for _, lb in ev), ev[-3:]                  # it did run in workers
    assert serial["points"] == par["points"]                            # bit-identical poses
    assert serial["summary"] == par["summary"]
    nums = _numbers(ev)
    assert nums == sorted(nums) and abs(nums[-1] - 1.0) < 1e-12


def test_parallel_design_search_identical():
    from softrobot_sim.inverse_design import optimize_geometry
    from softrobot_sim.loader import load_toml
    d = load_toml(ROOT / "designs" / "tdcr_notched_tpu95.toml")
    tg = {"target_angle": 60.0, "objective": "stiffness"}
    strip = lambda res: [{k: v for k, v in c.items() if k != "seconds"} for c in res["candidates"]]  # noqa
    os.environ["SOFTROBOT_SIM_WORKERS"] = "1"
    try:
        a = optimize_geometry(d, tg, n_init=6, n_refine=0, log=None)
    finally:
        os.environ.pop("SOFTROBOT_SIM_WORKERS")
    b = optimize_geometry(d, tg, n_init=6, n_refine=0, log=None)
    assert strip(a) == strip(b)
    assert a["best"]["params"] == b["best"]["params"]


def test_app_jobs_report_progress_and_phase():
    from softrobot_sim import server_api as sa
    S = sa.Session()
    seen = []
    S.load("designs/tdcr_notched_tpu95.toml")     # (the job thread swaps sys.stdout itself: no _quiet here)
    while True:
        st = S.job_status()
        seen.append((st["progress"], st.get("phase")))
        if st["state"] != "running":
            break
        time.sleep(0.02)
    assert st["state"] == "done", st.get("error")
    S.run(None, 8)
    while True:
        st = S.job_status()
        seen.append((st["progress"], st.get("phase")))
        if st["state"] != "running":
            break
        time.sleep(0.02)
    assert st["state"] == "done", st.get("error")
    assert st["progress"] == 1.0
    phases = {ph for _, ph in seen if ph}
    assert any(ph.startswith("Load step") for ph in phases) or "Sweeping loads" in phases, phases
    nums = [p for p, ph in seen[len(seen) // 2:] if p is not None]
    assert all(0.0 <= p <= 1.0 for p in nums)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t0 = time.time()
            try:
                fn()
                print(f"PASS {name} ({time.time() - t0:.1f} s)")
            except Exception as e:  # noqa
                failed += 1
                import traceback
                print(f"FAIL {name}: {type(e).__name__}: {e}")
                traceback.print_exc()
    print(f"\n{'all passed' if not failed else f'{failed} failed'}")
    sys.exit(1 if failed else 0)
