"""
Material packs: shareable files of materials, multi-material bonds and manufacturing processes.

A pack is one TOML file, data only (no code), for example a lab's calibrated filaments for one printer,
or the materials of a casting process:

    [pack]
    name = "Our lab - X1C TPU"          # required, shown in the app
    description = "Calibrated on our Bambu X1C, 0.2 mm layers"
    author = "Soft Robotics Lab"
    version = "2"

    [material."TPU_95A@x1c"]            # same keys as data/materials.toml
    based_on = "TPU_95A"                # optional: start from an existing material, change some values
    modulus_scale = 0.93

    [interface."TPU-PLA"]               # multi-material bond: material or family names
    bond_strength = 4.2
    Kt = 1.5

    [process.sla]                       # a manufacturing process (see registry.py)
    label = "Resin printing (SLA/DLP)"
    layered = true
    set = { layer_Kt = 1.05 }

Installing copies the file into <workspace>/data/packs/ after checking it. Packs load after the
built-in library and before your own calibrations (data/materials_user.toml), in file-name order.
Removing a pack deletes only that copy.
"""
from __future__ import annotations

import dataclasses
import math
import re
import tomllib
from pathlib import Path

from . import paths, tomlw

FORMAT = 1                     # pack file format this version reads
MAX_BYTES = 1_000_000
NAME_RE = re.compile(r"^[A-Za-z0-9_@.+\-() ]{1,64}$")             # material names (used in configs)
PACK_NAME_RE = re.compile(r'^[^\x00-\x1f"\\]{1,64}$')                  # pack names (only shown)
PROCESS_RE = re.compile(r"^[a-z0-9_]{1,32}$")
TOP_KEYS = {"pack", "material", "interface", "process"}
PACK_KEYS = {"name", "description", "author", "version", "format", "url", "license"}


def pack_dir() -> Path:
    return paths.WORK / "data" / "packs"


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_").lower()[:60] or "pack"


def _read(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# ============================================================================ installed packs
def _files():
    d = pack_dir()
    return sorted(d.glob("*.toml")) if d.is_dir() else []


def installed() -> list[dict]:
    """Summary of every installed pack (a pack that no longer reads is listed with its error)."""
    out = []
    for f in _files():
        try:
            d = _read(f)
            p = d.get("pack", {})
            out.append({"file": f.name, "name": str(p.get("name") or f.stem),
                        "description": str(p.get("description", "")), "author": str(p.get("author", "")),
                        "version": str(p.get("version", "")),
                        "materials": sorted(d.get("material", {})), "interfaces": sorted(d.get("interface", {})),
                        "processes": sorted(d.get("process", {}))})
        except Exception as e:  # noqa
            out.append({"file": f.name, "name": f.stem, "error": f"{type(e).__name__}: {e}",
                        "materials": [], "interfaces": [], "processes": []})
    return out


def pack_layers() -> list[tuple[str, dict]]:
    """(pack name, data) of every readable installed pack, in load order."""
    out = []
    for f in _files():
        try:
            d = _read(f)
            out.append((str(d.get("pack", {}).get("name") or f.stem), d))
        except Exception:  # noqa - a broken pack is skipped (and shown with its error in installed())
            pass
    return out


def pack_processes():
    from .registry import Process
    out = []
    for name, d in pack_layers():
        for key, p in d.get("process", {}).items():
            try:
                out.append(_process_from(key, p, name, Process))
            except Exception:  # noqa
                pass
    return out


def _process_from(key, p, pack_name, Process):
    return Process(key=str(key).lower(), label=str(p.get("label") or key), layered=bool(p.get("layered", True)),
                   set={k: float(v) for k, v in dict(p.get("set", {})).items()},
                   scale={k: float(v) for k, v in dict(p.get("scale", {})).items()},
                   description=str(p.get("description", "")), source=pack_name)


# ============================================================================ merging into the library
def merge_layer(mats: dict, inter: dict, data: dict, pack: str = "", problems: list | None = None):
    """Add one layer (a pack or the user's calibrations) to {name: Material} and the interfaces.
    `based_on` may name a material of an earlier layer, of this layer, or any TPU_<shore>A."""
    from .materials import _mat_from_dict, tpu_from_shore
    todo = dict(data.get("material", {}))
    while todo:
        progress = False
        for name, entry in list(todo.items()):
            parent = entry.get("based_on")
            base = None
            if parent:
                if parent in mats:
                    base = mats[parent].to_dict()
                elif parent in todo:
                    continue                                   # defined later in this layer
                elif re.fullmatch(r"TPU_\d+(\.\d+)?A", str(parent), re.I):
                    base = tpu_from_shore(float(str(parent)[4:-1])).to_dict()
                elif problems is not None:
                    problems.append(f"material '{name}': based_on '{parent}' is not a known material")
            d = dict(base or {})
            d.update(entry)
            d["pack"] = pack
            mats[name] = _mat_from_dict(name, d)
            del todo[name]
            progress = True
        if not progress:                                       # based_on loop
            if problems is not None:
                problems.append("materials based on each other in a loop: " + ", ".join(todo))
            break
    inter.update(data.get("interface", {}))


# ============================================================================ checking
def _field_types():
    from .materials import Material
    out = {}
    for f in dataclasses.fields(Material):
        if f.name in ("name", "pack"):
            continue
        dv = f.default
        out[f.name] = "list" if f.name.startswith("curve_") else (
            "str" if isinstance(dv, str) else "num")
    return out


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check(data, replacing_file: str | None = None) -> dict:
    """Validate pack data against the current library. Returns a report with 'errors' (the pack is
    refused) and 'warnings' (installed anyway)."""
    from .materials import load_library, _load_toml, LIB_FILE
    rep = {"name": "", "materials": [], "interfaces": [], "processes": [], "warnings": [], "errors": []}
    err, warn = rep["errors"], rep["warnings"]
    if not isinstance(data, dict):
        err.append("not a TOML table")
        return rep
    for k in data:
        if k not in TOP_KEYS:
            warn.append(f"unknown section [{k}] ignored")
    p = data.get("pack")
    if not isinstance(p, dict) or not str(p.get("name", "")).strip():
        err.append('missing [pack] name = "..." (every pack needs a name)')
        p = p if isinstance(p, dict) else {}
    name = str(p.get("name", "")).strip()
    rep["name"] = name
    if name and not PACK_NAME_RE.match(name):
        err.append(f"pack name '{name}': at most 64 characters, no quotes, backslashes or line breaks")
    for k in p:
        if k not in PACK_KEYS:
            warn.append(f"[pack] {k} ignored")
    fmt = p.get("format", 1)
    if not isinstance(fmt, int) or fmt > FORMAT:
        err.append(f"pack format {fmt} needs a newer SoftRobot Sim (this version reads format {FORMAT})")

    mats_in = data.get("material", {})
    inter_in = data.get("interface", {})
    proc_in = data.get("process", {})
    for sect, v in (("material", mats_in), ("interface", inter_in), ("process", proc_in)):
        if not isinstance(v, dict):
            err.append(f"[{sect}] must be a table of named entries")
            return rep
    if not (mats_in or inter_in or proc_in):
        err.append("the pack has no [material.*], [interface.*] or [process.*] entries")

    # ---- materials: field types first
    types = _field_types()
    for mname, e in mats_in.items():
        where = f"material '{mname}'"
        if not NAME_RE.match(str(mname)):
            err.append(f"{where}: name may use letters, digits, spaces and _ @ . + - ( ), at most 64")
        if not isinstance(e, dict):
            err.append(f"{where}: must be a table")
            continue
        for k, v in e.items():
            if k in ("based_on", "history"):
                if not isinstance(v, str):
                    err.append(f"{where}: {k} must be text")
                continue
            t = types.get(k)
            if t is None:
                warn.append(f"{where}: unknown key '{k}' ignored")
            elif t == "num" and not _is_num(v):
                err.append(f"{where}: {k} must be a number, got {v!r}")
            elif t == "str" and not isinstance(v, str):
                err.append(f"{where}: {k} must be text, got {v!r}")
            elif t == "list" and not (isinstance(v, list) and len(v) >= 2 and all(_is_num(x) for x in v)):
                err.append(f"{where}: {k} must be a list of at least 2 numbers")
        if "model" in e and e["model"] not in ("hyperelastic", "elastoplastic"):
            err.append(f"{where}: model must be \"hyperelastic\" or \"elastoplastic\"")
        cs, cy = e.get("curve_strain"), e.get("curve_stress")
        if (cs is None) != (cy is None):
            err.append(f"{where}: give both curve_strain and curve_stress, or neither")
        elif isinstance(cs, list) and isinstance(cy, list):
            if len(cs) != len(cy):
                err.append(f"{where}: curve_strain and curve_stress need the same length")
            elif any(b <= a for a, b in zip(cs, cs[1:])):
                err.append(f"{where}: curve_strain must increase")
    if err:
        return rep

    # ---- build them on top of the library (+ the other installed packs) and check the results
    base = _load_toml(LIB_FILE)
    builtin = set(base.get("material", {}))
    mats, inter = load_library(include_user=False)[:2]
    for pname, pdata in pack_layers_except(replacing_file):
        merge_layer(mats, inter, pdata, pname)
    others = {m: mt.pack for m, mt in mats.items() if mt.pack}
    problems = []
    merge_layer(mats, inter, {"material": mats_in}, name, problems)
    err.extend(problems)
    for mname in mats_in:
        m = mats.get(mname)
        if m is None:
            continue
        try:
            e0 = m.initial_modulus()
            s = m.stress(0.05)
            ok = math.isfinite(e0) and e0 > 0 and math.isfinite(float(s))
        except Exception as ex:  # noqa
            ok, e0 = False, f"{type(ex).__name__}: {ex}"
        if not ok:
            err.append(f"material '{mname}': the stress-strain curve does not work (initial modulus {e0})")
        for k in ("density", "uts", "elong_break", "tear_energy", "modulus_scale"):
            if not (getattr(m, k) > 0):
                err.append(f"material '{mname}': {k} must be positive")
        for k in ("kz_strength", "kz_strain", "kz_tear"):
            if not (0 < getattr(m, k) <= 1.5):
                warn.append(f"material '{mname}': {k} = {getattr(m, k)} is unusual (interlayer / in-plane ratio)")
        if mname in builtin:
            warn.append(f"material '{mname}' replaces the built-in one while the pack is installed "
                        f"(a name like '{mname}@{_slug(name)}' keeps both)")
        elif mname in others and others[mname] != name:
            warn.append(f"material '{mname}' is also in pack '{others[mname]}' (packs load in file-name "
                        f"order; the later one wins)")
        rep["materials"].append(mname)

    # ---- interfaces
    for k, e in inter_in.items():
        where = f"interface '{k}'"
        if "-" not in str(k):
            err.append(f"{where}: name two materials or families, e.g. \"TPU-PLA\"")
        if not isinstance(e, dict):
            err.append(f"{where}: must be a table")
            continue
        if not (_is_num(e.get("bond_strength")) and e["bond_strength"] > 0):
            err.append(f"{where}: bond_strength (MPa) must be a positive number")
        if "Kt" in e and not (_is_num(e["Kt"]) and e["Kt"] >= 1.0):
            err.append(f"{where}: Kt must be a number of at least 1")
        rep["interfaces"].append(str(k))

    # ---- processes
    from .registry import _PROCESSES, Process
    for k, e in proc_in.items():
        where = f"process '{k}'"
        if not PROCESS_RE.match(str(k)):
            err.append(f"{where}: key may use lower-case letters, digits and _, at most 32")
            continue
        if k in _PROCESSES:
            err.append(f"{where}: cannot replace the built-in process (choose another key)")
            continue
        if not isinstance(e, dict):
            err.append(f"{where}: must be a table")
            continue
        for sub in ("set", "scale"):
            t = e.get(sub, {})
            if not isinstance(t, dict):
                err.append(f"{where}: {sub} must be a table of material fields")
                continue
            for fk, fv in t.items():
                if types.get(fk) != "num":
                    err.append(f"{where}: {sub}.{fk} is not a numeric material field")
                elif not _is_num(fv) or (sub == "scale" and fv <= 0):
                    err.append(f"{where}: {sub}.{fk} must be a {'positive ' if sub == 'scale' else ''}number")
        if "layered" in e and not isinstance(e["layered"], bool):
            err.append(f"{where}: layered must be true or false")
        if not err:
            _process_from(k, e, name, Process)
        rep["processes"].append(str(k))
    return rep


def pack_layers_except(file_name: str | None):
    return [(n, d) for (n, d), f in zip(pack_layers(), [f.name for f in _files() if _readable(f)])
            if f != file_name]


def _readable(f):
    try:
        _read(f)
        return True
    except Exception:  # noqa
        return False


# ============================================================================ install / remove / export
def install(content: bytes | str, filename: str = "pack.toml") -> dict:
    """Check a pack and copy it into the workspace. Raises ValueError (with the report) if refused."""
    raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{filename}: larger than {MAX_BYTES // 1000} kB, not a material pack")
    try:
        text = raw.decode("utf-8-sig")
        data = tomllib.loads(text)
    except UnicodeDecodeError:
        raise ValueError(f"{filename}: not a text file") from None
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{filename}: not valid TOML ({e})") from None
    name = str((data.get("pack") or {}).get("name", "")).strip() if isinstance(data.get("pack"), dict) else ""
    same = next((p["file"] for p in installed() if name and p["name"] == name), None)
    rep = check(data, replacing_file=same)
    if rep["errors"]:
        raise PackError(rep)
    d = pack_dir()
    d.mkdir(parents=True, exist_ok=True)
    target = same or f"{_slug(name)}.toml"
    if not same:
        n = 2
        while (d / target).exists():
            target = f"{_slug(name)}_{n}.toml"
            n += 1
    # Store with LF and newline="": in Windows text mode a CRLF file would become \r\r\n,
    # which TOML rejects, and the pack would silently not load
    (d / target).write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="")
    rep.update(file=target, replaced=bool(same))
    return rep


class PackError(ValueError):
    def __init__(self, report):
        self.report = report
        super().__init__("pack refused: " + "; ".join(report["errors"]))


def remove(name: str) -> dict:
    for p in installed():
        if name in (p["name"], p["file"], Path(p["file"]).stem):
            (pack_dir() / p["file"]).unlink()
            return {"removed": p["name"], "file": p["file"]}
    raise ValueError(f"no installed pack named '{name}'")


def export(material_names, name: str, description: str = "", author: str = "", version: str = "1",
           process_keys=()) -> str:
    """A self-contained pack (TOML text) with the given materials, the interfaces between them and the
    given pack-defined processes. Materials are written in full, so the pack does not depend on the
    library version or on other packs."""
    from .materials import load_library, get_material, _load_toml, USER_LIB_FILE
    from . import registry
    name = name.strip()
    if not PACK_NAME_RE.match(name):
        raise ValueError("pack name: at most 64 characters, no quotes, backslashes or line breaks")
    names = list(dict.fromkeys(material_names))
    procs = [registry.process(k) for k in dict.fromkeys(process_keys)]
    if not names and not procs:
        raise ValueError("choose at least one material or process to export")
    mats, inter = load_library()[:2]
    user_raw = _load_toml(USER_LIB_FILE).get("material", {})
    lines = [f"# SoftRobot Sim material pack, written by SoftRobot Sim. Install it with",
             f"# File > Import material pack (or: softrobot-sim packs import <file>).", ""]
    lines += tomlw.table("pack", {"name": name, "description": description or None, "author": author or None,
                                  "version": version or None, "format": FORMAT})
    families = set()
    for n in names:
        m = mats.get(n) or get_material(n)
        d = m.to_dict()
        for k in ("name", "pack"):
            d.pop(k, None)
        hist = user_raw.get(n, {}).get("history")
        if hist:
            d["history"] = hist
        families.add(m.family)
        lines += tomlw.table(f"material.{tomlw.key(n)}", d)
    keys = set(names) | families
    for k, v in inter.items():
        a, _, b = k.partition("-")
        if a in keys and b in keys:
            lines += tomlw.table(f"interface.{tomlw.key(k)}", dict(v))
    for p in procs:
        if p.source == "built-in":
            continue                                   # every installation has the built-ins
        lines += tomlw.table(f"process.{p.key}", {"label": p.label, "layered": p.layered,
                                                  "description": p.description or None,
                                                  "set": p.set or None, "scale": p.scale or None})
    text = "\n".join(lines)
    rep = check(tomllib.loads(text))
    if rep["errors"]:                                  # should not happen: refuse to write a bad pack
        raise ValueError("exported pack does not check: " + "; ".join(rep["errors"]))
    return text
