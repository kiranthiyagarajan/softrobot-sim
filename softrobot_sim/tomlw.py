"""Minimal TOML writer for the files the app writes (calibrated materials, material packs)."""
from __future__ import annotations

import math
import re

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def key(k) -> str:
    k = str(k)
    return k if _BARE.match(k) else string(k)


def string(s) -> str:
    s = str(s).replace("\\", "\\\\").replace('"', '\\"')
    s = s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return '"' + s + '"'


def value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    try:                                       # numpy scalars and arrays without importing numpy
        import numpy as np
        if isinstance(v, np.ndarray):
            v = v.tolist()
        elif isinstance(v, np.generic):
            v = v.item()
    except ImportError:  # noqa
        pass
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"cannot write {v} to TOML")
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{key(k)} = {value(x)}" for k, x in v.items() if x is not None) + " }"
    return string(v)


def table(name: str, vals: dict) -> list[str]:
    """[name] followed by its key = value lines (None values are left out)."""
    lines = [f"[{name}]"]
    lines += [f"{key(k)} = {value(v)}" for k, v in vals.items() if v is not None]
    return lines + [""]
