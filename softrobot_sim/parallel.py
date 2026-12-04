"""
Run independent simulations on several CPU cores.

Each item is computed by the same code from the same inputs as in a one-by-one run, so the results
are identical; only the wall-clock time changes. The workers are separate processes, because the
solvers are Python loops over small NumPy arrays, which threads cannot run at the same time.

    results = parallel.map_items(fn, items, context=model, setup=(rebuild_model, (path,)),
                                 label="Workspace pose")

fn(context, item) must be a module-level function. In a worker the context is made once by
setup = (function, args) (for example: build the model again from its file, which is quicker than
sending a large model to every process); in the calling process `context` is used as it is. Without
a setup the items run one by one in the calling process.

SOFTROBOT_SIM_WORKERS=1 turns parallel runs off; SOFTROBOT_SIM_WORKERS=N sets the number of worker
processes (default: number of CPU cores - 1, at most 8).
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import io
import multiprocessing as mp
import os
import pickle

from . import progress as prog

_ctx = None


def n_workers(n_items):
    env = os.environ.get("SOFTROBOT_SIM_WORKERS", "").strip()
    if env:
        try:
            n = int(env)
        except ValueError:
            n = 1
    else:
        n = min(8, (os.cpu_count() or 2) - 1)
    return max(1, min(n, n_items))


def rebuild_model(input_path, config_path=None, overrides=None):
    """setup helper: the model of a design file, mesh or sliced file, built the same way as when it
    was opened (prints suppressed)."""
    from .loader import build
    return build(input_path, config_path, overrides, verbose=False, write_default_config=False)[1]


def _init(setup):
    global _ctx
    os.environ["SOFTROBOT_SIM_WORKERS"] = "1"             # no pools inside the workers
    os.environ["SOFTROBOT_SIM_NO_UPDATE_CHECK"] = "1"
    if setup is not None:
        fn, args = setup
        with contextlib.redirect_stdout(io.StringIO()):
            _ctx = fn(*args)


def _run(fn, i, item):
    with contextlib.redirect_stdout(io.StringIO()):
        return i, fn(_ctx, item)


def map_items(fn, items, context=None, setup=None, label="Item", cancelled=None, on_result=None,
              min_items=4, max_workers=None, log=print):
    """[fn(context, item) for item in items], on several cores when a setup is given and there are
    enough items. on_result(i, result) is called as results arrive (in any order). If cancelled()
    becomes true, the remaining items are skipped and their results are None."""
    items = list(items)
    n = len(items)
    nw = n_workers(n)
    if max_workers is not None:
        nw = max(1, min(nw, int(max_workers)))
    if setup is not None and nw > 1 and n >= min_items:
        try:
            return _pool(fn, items, setup, nw, label, cancelled, on_result)
        except (cf.process.BrokenProcessPool, OSError, pickle.PicklingError, AttributeError, TypeError) as e:
            if log:
                log(f"(could not start worker processes: {type(e).__name__}: {e}; running on one core)")
    results = [None] * n
    for i, x in enumerate(prog.each(items, lambda i, n: f"{label} {i + 1} of {n}")):
        if cancelled is not None and cancelled():
            break
        results[i] = fn(context, x)
        if on_result is not None:
            on_result(i, results[i])
    return results


def _pool(fn, items, setup, nw, label, cancelled, on_result):
    n = len(items)
    results = [None] * n
    done = 0
    prog.update(0.0, f"{label}s: starting {nw} worker processes")
    with cf.ProcessPoolExecutor(max_workers=nw, mp_context=mp.get_context("spawn"),
                                initializer=_init, initargs=(setup,)) as ex:
        futs = [ex.submit(_run, fn, i, x) for i, x in enumerate(items)]
        try:
            for f in cf.as_completed(futs):
                i, r = f.result()
                results[i] = r
                done += 1
                prog.step(done, n, f"{label} {done} of {n} ({nw} cores)")
                if on_result is not None:
                    on_result(i, r)
                if cancelled is not None and cancelled():
                    break
        finally:
            for f in futs:
                f.cancel()
    return results
