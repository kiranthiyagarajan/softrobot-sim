"""Backend for the desktop-style UI (app.py): wraps loader / studies / calibration as JSON."""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from . import loader
from .loader import load_toml, find_config, default_config_text, GEOMETRY_EXT
from .part_model import PartModel, merge_cfg
from .part_study import PartStudy
from .tdcr import TDCRModel
from .geometry import parametric
from .failure import MODE_LABEL, MODES

from . import paths
from . import progress as prog
ROOT = paths.WORK                     # writable workspace (= the repository in a source checkout)
UPLOADS = paths.UPLOADS
RESULTS = paths.RESULTS
DESIGN_DIRS = [paths.DESIGNS]
FILE_DIRS = [paths.EXAMPLES, UPLOADS]
EXTRA_MODES = ["anchor_pullout", "tendon_cutting", "ballooning", "wall_rupture", "wall_layer_separation",
               "corner_layer_separation", "sll_debond", "wall_contact"]


# ====================================================================== helpers
def clean(o):
    """JSON-safe: numpy -> python, NaN/inf -> None."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return f if math.isfinite(f) else None
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def rel(p):
    """Path as the UI shows it: relative to the workspace (or to the bundled resources)."""
    q = Path(p).resolve()
    for r in paths.ROOTS:
        try:
            return q.relative_to(r).as_posix()
        except ValueError:
            pass
    return str(p)


def safe_path(p):
    """Resolve a UI path; only files inside the workspace or the bundled resources are allowed."""
    if Path(p).is_absolute():
        q = Path(p).resolve()
    else:
        cands = [(r / p).resolve() for r in paths.ROOTS]
        q = next((c for c in cands if c.exists()), cands[0])
    if not any(r in q.parents or q == r for r in paths.ROOTS):
        raise ValueError("path outside the project folder")
    return q


class _Tee(io.TextIOBase):
    def __init__(self, job):
        self.job = job
        self.buf = ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.job.log(line)
        return len(s)


# ====================================================================== TOML text patching
_VAL_RE = r"(\s*=\s*)([^#\n]*?)(\s*(#.*)?)$"


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def patch_toml_text(text, section, key, value):
    """Set key in [section] keeping comments/layout. section '' = top level."""
    lines = text.split("\n")
    cur = ""
    start = 0 if section == "" else None
    end = len(lines)
    for i, ln in enumerate(lines):
        m = re.match(r"\s*\[([^\]]+)\]", ln)
        if m:
            if start is not None and cur == section:
                end = i
                break
            cur = m.group(1).strip()
            if cur == section:
                start = i + 1
    qkey = re.escape(str(key))
    if start is not None:
        for i in range(start, end):
            m = re.match(rf"(\s*\"?{qkey}\"?){_VAL_RE}", lines[i])
            if m:
                lines[i] = m.group(1) + m.group(2) + toml_value(value) + (m.group(4) or "")
                return "\n".join(lines)
        k = str(key)
        ins = (k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else f'"{k}"') + " = " + toml_value(value)
        j = end
        while j > start and lines[j - 1].strip() == "":
            j -= 1
        lines.insert(j, ins)
        return "\n".join(lines)
    k = str(key)
    ins = (k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else f'"{k}"') + " = " + toml_value(value)
    return text.rstrip("\n") + f"\n\n[{section}]\n{ins}\n"


# ====================================================================== geometry for the viewport
def section_boxes(sec, max_boxes=48):
    """Approximate a cross-section by boxes (y-bands x z-runs) for 3-D drawing."""
    Yf = np.asarray(sec.Y, float).ravel()
    Zf = np.asarray(sec.Z, float).ravel()
    mid = np.asarray(sec.mat_id).ravel()
    cav = np.asarray(sec.cavity_mask).ravel() if getattr(sec, "cavity_mask", None) is not None else \
        np.zeros_like(mid, bool)
    dz = float(getattr(sec, "dz", None) or np.sqrt(np.median(sec.cell)))
    h = max(float(getattr(sec, "bin_h", dz)), dz)
    out = []
    for kind, mask in (("solid", mid >= 0), ("cavity", cav & (mid < 0))):
        if not mask.any():
            continue
        y, z, mm = Yf[mask], Zf[mask], mid[mask]
        y0 = y.min() - 0.5 * h
        b = np.floor((y - y0) / h).astype(int)
        nb = b.max() + 1
        order = np.lexsort((z, b))
        y, z, mm, b = y[order], z[order], mm[order], b[order]
        bounds = np.searchsorted(b, np.arange(nb + 1))
        tol = max(2.5 * dz, 0.25)
        for attempt in range(4):
            boxes = []
            open_runs = []                    # [ylo, yhi, zlo, zhi, mat]
            for k in range(nb):
                zs = z[bounds[k]:bounds[k + 1]]
                ms = mm[bounds[k]:bounds[k + 1]]
                runs = []
                if len(zs):
                    cut = np.nonzero(np.diff(zs) > 1.6 * dz)[0]
                    st = np.r_[0, cut + 1]
                    en = np.r_[cut, len(zs) - 1]
                    for a, e in zip(st, en):
                        mat = int(np.bincount(ms[a:e + 1].clip(0)).argmax()) if kind == "solid" else -1
                        runs.append([zs[a] - 0.5 * dz, zs[e] + 0.5 * dz, mat])
                ylo = y0 + k * h
                # compare with the box's first band (o[5], o[6]), not its growing extent: comparing
                # with the extent lets it creep by tol per band and squares off round edges
                same = len(runs) == len(open_runs) and all(
                    abs(r[0] - o[5]) < tol and abs(r[1] - o[6]) < tol and r[2] == o[4]
                    for r, o in zip(runs, open_runs))
                if same and runs:
                    for r, o in zip(runs, open_runs):
                        o[1] = ylo + h
                        o[2] = min(o[2], r[0]); o[3] = max(o[3], r[1])
                else:
                    boxes += open_runs
                    open_runs = [[ylo, ylo + h, r[0], r[1], r[2], r[0], r[1]] for r in runs]
            boxes += open_runs
            if len(boxes) <= max_boxes:
                break
            tol *= 2.5
        for bx in boxes:
            out.append([round(float(v), 4) for v in bx[:4]] + [int(bx[4]), 1 if kind == "cavity" else 0])
    return out


# ====================================================================== job runner
class Job:
    def __init__(self, name):
        self.name = name
        self.lines = []
        self.state = "running"
        self.result = None
        self.error = None
        self.progress = 0.0           # 0..1, or None while the length of the current stage is unknown
        self.phase = ""               # what is happening now (shown under the progress bar)
        self.partial = []
        self.t0 = time.time()
        self.lock = threading.Lock()

    def log(self, line):
        with self.lock:
            self.lines.append(line)

    def report(self, frac, label):
        """progress.listen() target."""
        self.progress = frac
        if label:
            self.phase = label


# ====================================================================== session
class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.job = None
        self.vox_cache = {}
        self.path = None
        self.kind = None
        self.model = None
        self.study = None
        self.cfg = None
        self.cfg_path = None
        self.sweep = None
        self.sweep_extra = {}
        self.log_hist = []
        self.variant = None
        self.cancel = False
        self.study_results = []
        self._base_vm = None
        self.inbox = {"version": 0, "path": None, "source": None, "t": None}
        self.run_opts = {}
        self._views = {}
        self.workspace_result = None
        self.design_result = None

    # ------------------------------------------------------------ jobs
    def start_job(self, name, fn, *args):
        with self.lock:
            if self.job is not None and self.job.state == "running":
                raise RuntimeError(f"busy: {self.job.name} is still running")
            job = Job(name)
            self.job = job

        def run():
            old = sys.stdout
            sys.stdout = _Tee(job)
            try:
                with prog.listen(job.report):
                    job.result = fn(job, *args)
                job.progress = 1.0
                job.state = "done"
            except Exception as e:  # noqa
                job.error = f"{type(e).__name__}: {e}"
                job.log("ERROR " + job.error)
                for ln in traceback.format_exc().splitlines()[-6:]:
                    job.log("  " + ln)
                job.state = "error"
            finally:
                sys.stdout = old
                job.log(f"[{name}] finished in {time.time() - job.t0:.1f} s")
                self.log_hist.extend(job.lines[-400:])
                self.log_hist = self.log_hist[-2000:]

        threading.Thread(target=run, daemon=True).start()
        return {"job": name}

    def job_status(self, since=0):
        j = self.job
        if j is None:
            return {"state": "idle", "lines": [], "n": 0}
        with j.lock:
            lines = j.lines[since:]
            n = len(j.lines)
        out = {"name": j.name, "state": j.state, "lines": lines, "n": n, "progress": j.progress,
               "phase": j.phase, "error": j.error, "elapsed": time.time() - j.t0}
        if j.partial:
            out["partial"] = clean(j.partial)
        if j.state != "running":
            out["result"] = j.result
        return out

    # ------------------------------------------------------------ files
    def list_files(self):
        out = []
        for d in DESIGN_DIRS:
            for p in sorted(d.glob("*.toml")):
                out.append({"path": rel(p), "name": p.name, "group": "Parametric designs", "kind": "design"})
        for d in FILE_DIRS:
            if not d.exists():
                continue
            grp = "Uploads" if d == UPLOADS else "Example parts"
            geo_cfgs = {find_config(q).name for q in d.iterdir() if q.is_file() and q.name.lower().endswith(GEOMETRY_EXT)}
            for p in sorted(d.iterdir()):
                n = p.name.lower()
                if d == UPLOADS and p.is_file() and n.endswith(".toml") and p.name not in geo_cfgs:
                    out.append({"path": rel(p), "name": p.name, "group": "Uploads", "kind": "design"})
                    continue
                if p.is_file() and n.endswith(GEOMETRY_EXT):
                    sliced = n.endswith(".gcode.3mf") or n.endswith((".gcode", ".gco", ".g", ".bgcode"))
                    out.append({"path": rel(p), "name": p.name, "group": grp,
                                "kind": "sliced" if sliced else "mesh",
                                "has_config": find_config(p).exists(),
                                "size_kb": round(p.stat().st_size / 1024, 1)})
        return out

    def upload(self, filename, data: bytes):
        name = Path(filename).name
        if not name.lower().endswith(GEOMETRY_EXT + (".toml", ".csv")):
            raise ValueError(f"unsupported file type: {name}")
        name = re.sub(r"[^A-Za-z0-9_.@ -]", "_", name)
        UPLOADS.mkdir(exist_ok=True)
        dst = UPLOADS / name
        dst.write_bytes(data)
        return {"path": rel(dst), "name": name}

    # ------------------------------------------------------------ inbox (slicer hook / watched folder)
    def inbox_add(self, path, source="slicer"):
        """A newly sliced file arrived: the open UI picks it up through /api/ping and simulates it."""
        p = safe_path(path)
        if not p.is_file():
            raise FileNotFoundError(rel(p))
        with self.lock:
            self.inbox = {"version": self.inbox["version"] + 1, "path": rel(p), "source": source,
                          "t": time.time()}
        print(f"New file from {source}: {rel(p)}")
        return dict(self.inbox)

    def ping(self):
        j = self.job
        from softrobot_sim import desktop
        return {"inbox": dict(self.inbox), "model": self.path,
                "job": None if j is None else {"name": j.name, "state": j.state},
                "pid": os.getpid(), "window": desktop.WINDOW_OPEN, "platform": sys.platform}

    def import_file(self, src, source="watch", name=None):
        """Copy a file from outside the project into uploads/ (keeping its settings file) and announce it."""
        src = Path(src)
        name = re.sub(r"[^A-Za-z0-9_.@ -]", "_", name or src.name)
        UPLOADS.mkdir(exist_ok=True)
        dst = UPLOADS / name
        dst.write_bytes(src.read_bytes())
        cfg_src, cfg_dst = find_config(src), find_config(dst)
        if cfg_src.exists() and not cfg_dst.exists():
            cfg_dst.write_bytes(cfg_src.read_bytes())
        return self.inbox_add(rel(dst), source)

    # ------------------------------------------------------------ build
    def _voxelise(self, p, user_cfg):
        pc = merge_cfg(user_cfg)["part"]
        key = (str(p), p.stat().st_mtime, float(pc.get("voxel", 0.1)), str(pc.get("object", "")),
               float(pc.get("layer_height", 0.2)))
        vm = self.vox_cache.get(key)
        if vm is None:
            vm = loader.voxelise_file(p, user_cfg, verbose=True)
            self.vox_cache = {key: vm}
        else:
            print(f"Re-using voxel model of {p.name}")
        return vm

    def _build(self, job, path):
        p = safe_path(path)
        if p.suffix.lower() == ".toml":
            with prog.stage(0.0, 1.0, "Building the model from the design file"):
                kind, model, study, cfg = loader.build(p, verbose=True)
            cfg_path = p
        else:
            cfg_path = find_config(p)
            user_cfg = load_toml(cfg_path) if cfg_path.exists() else {}
            with prog.stage(0.0, 0.6, "Reading the file"):
                vm = self._voxelise(p, user_cfg)
            if not cfg_path.exists():
                cfg_path.write_text(default_config_text(vm, "tdcr"), encoding="utf-8")
                print(f"No settings file yet - wrote template {cfg_path.name}")
                user_cfg = load_toml(cfg_path)
            cfg = merge_cfg(user_cfg)
            print("Building cross-sections and rod model ...")
            from .part3d import build_part_models
            with prog.stage(0.6, 0.9, "Building cross-sections"):
                pm = PartModel(vm, cfg)
            with prog.stage(0.9, 1.0, "Building the rod model"):
                model, study = build_part_models(pm)
            kind = "part"
        with self.lock:
            self.path, self.kind, self.model, self.study, self.cfg = rel(p), kind, model, study, cfg
            self.cfg_path = cfg_path
            self.sweep = None
            self.sweep_extra = {}
            self.variant = None
            self._base_vm = None
            self.study_results = []
            self.run_opts = {}
            self._views = {}
            self.workspace_result = None
            self.design_result = None
        print(model.describe())
        if study is not None and study.pneu is not None:
            print(study.pneu.describe())
        return self.model_info()

    def load(self, path):
        return self.start_job("load", self._build, path)

    # ------------------------------------------------------------ model description for the UI
    def _robot_type(self):
        return "tdcr" if self.kind in ("parametric_tdcr", "tdcr3d") else self.model.type

    @property
    def is3d(self):
        return bool(getattr(self.model, "is3d", False))

    def _view(self, step_index):
        """Planar-equivalent view of a 3-D step (sections rotated to the local bending axis)."""
        from .rod3d import planar_equivalent
        v = self._views.get(step_index)
        if v is None:
            v = planar_equivalent(self.model.rod, self.sweep.steps[step_index].sol)
            self._views = {step_index: v} if len(self._views) > 8 else {**self._views, step_index: v}
        return v

    def _tendon_default(self):
        m = self.model
        if self.is3d:
            return None
        if self.kind == "parametric_tdcr":
            return float(getattr(m, "r_t", 0.0))
        return self.study.r_default if self.study is not None else None

    def model_info(self):
        m, rod = self.model, self.model.rod
        mats, mat_index = [], {}
        secs, sec_ids, elems = [], {}, []
        tdef = self._tendon_default()
        for i, el in enumerate(rod.elements):
            sec = el.section
            if id(sec) not in sec_ids:
                sec_ids[id(sec)] = len(secs)
                loc = []
                for mt in sec.materials:
                    if mt.name not in mat_index:
                        mat_index[mt.name] = len(mats)
                        mats.append({"name": mt.name, "family": mt.family, "E0": mt.initial_modulus()
                                     if hasattr(mt, "initial_modulus") else None})
                    loc.append(mat_index[mt.name])
                bx = section_boxes(sec)
                for b in bx:
                    if b[5] == 0 and b[4] >= 0:
                        b[4] = loc[b[4]] if b[4] < len(loc) else 0
                secs.append(bx)
            ty = None if self.is3d else el.meta.get("tendon_y")
            if ty is None and tdef is not None and self._robot_type() == "tdcr":
                ty = [tdef]
            elems.append({"s0": el.s0, "s1": el.s1, "kind": el.kind, "sec": sec_ids[id(sec)],
                          "tendon_y": (list(ty)[:2] if ty is not None else None),
                          "Kt": max(float(el.meta.get("Kt_pos", 1.0)), float(el.meta.get("Kt_neg", 1.0)))})
        # render segments (split long elements)
        L = rod.length
        segmax = max(L / 300.0, 0.4)
        segs = []
        for i, el in enumerate(rod.elements):
            n = max(1, int(math.ceil((el.s1 - el.s0) / segmax)))
            for j in range(n):
                a = el.s0 + j * (el.s1 - el.s0) / n
                segs.append([a, a + (el.s1 - el.s0) / n, i])
        # regions: runs of element kinds (strip "#n")
        regions = []
        for i, el in enumerate(rod.elements):
            k = re.sub(r"\s*@.*$", "", el.kind)
            base_k = k.split("#")[0]
            if regions and regions[-1]["base"] == base_k and "#" not in k and "#" not in regions[-1]["kind"]:
                regions[-1]["s1"] = el.s1
                regions[-1]["elems"].append(i)
            else:
                regions.append({"kind": k, "base": base_k, "s0": el.s0, "s1": el.s1, "elems": [i]})
        cfg = self.cfg or {}
        info = {"path": self.path, "name": Path(self.path).name, "kind": self.kind, "type": self._robot_type(),
                "variant": self.variant,
                "length": L, "base_angle": math.degrees(rod.theta0), "materials": mats, "sections": secs,
                "elements": elems, "segments": segs, "regions": regions,
                "describe": m.describe(), "warnings": list(getattr(m, "warnings", [])),
                "config_path": rel(self.cfg_path) if self.cfg_path else None,
                "config_text": Path(self.cfg_path).read_text(encoding="utf-8") if self.cfg_path and
                Path(self.cfg_path).exists() else "",
                "ctx": {"orientation": m.ctx.orientation_name, "layer_height": m.ctx.layer_height,
                        "layer_normal": list(m.ctx.layer_normal)},
                "clamp_length": float(cfg.get("part", {}).get("clamp_length", 0.0)) if self.kind == "part" else 0.0}
        if self.kind == "part":
            info["info"] = m.info
            ps = dict(m.vm.print_summary or {})
            ps.pop("tool_filament", None)
            info["print"] = ps
            info["source_kind"] = m.vm.kind
            info["tool_mat"] = {str(t + 1): mt.name for t, mt in m.tool_mat.items()}
            info["voids"] = [{"kind": v.kind, "s0": float(m.s_edges[v.slices[0]]),
                              "s1": float(m.s_edges[min(v.slices[1] + 1, len(m.s_edges) - 1)]),
                              "area": v.mean_area, "span": v.span_frac}
                             for v in list(getattr(m, "lumens", [])) + list(getattr(m, "cavities", []))]
            info["notches"] = [dict(zip(("s", "depth", "rho", "Kt"), n)) if not isinstance(n, dict) else dict(n)
                              for n in getattr(m, "notch_info", [])]
            info["settings"] = {k: dict(v) for k, v in cfg.items() if isinstance(v, dict)}
            if self.study is not None and self.study.pneu is not None:
                info["chambers"] = self.study.pneu.describe()
        else:
            pm = m.planar if self.is3d else m
            info["tool_mat"] = {"body": pm.mat.name}
            if getattr(pm, "disk_mat", None) is not None:
                info["tool_mat"]["disks"] = pm.disk_mat.name
            info["voids"], info["notches"], info["settings"] = [], [], {}
        if self.is3d:
            info["is3d"] = True
            info["R0"] = np.asarray(rod.R0).ravel(order="F")          # columns d1, d2, d3
            info["tendons3d"] = [dict(seg=j, angle=a, y=y, z=z, s_end=se) for j, a, y, z, se in m.tendon_info]
            info["segments3d"] = [dict(length=sg["length"], n=sg["n"], radius=sg["radius"],
                                       max_force=sg["max_force"]) for sg in m.segments]
            info["payload_default"] = float(self.cfg.get("loads", {}).get("payload_g", 0.0))
            info["samples_default"] = int(self.cfg.get("workspace", {}).get("samples", 150))
        if self.is3d:
            info["dir_axes"] = list(m.uv_names) if self.kind == "part" else ["y", "z"]
            paths3 = []
            for t in m.tendons:                      # hole-following tendons: path for drawing (rod frame)
                if t.path is not None:
                    idx = np.linspace(0, len(t.path) - 1, min(60, len(t.path))).astype(int)
                    paths3.append([[float(rod.elements[i].s0), float(t.path[i, 0]), float(t.path[i, 1])] for i in idx])
                else:
                    paths3.append(None)
            for d3, pth, t in zip(info["tendons3d"], paths3, m.tendons):
                d3["path"] = pth
                d3["name"] = t.name
        if self.kind != "part":
            info["design"] = self.cfg
        elif self._voxel_design():
            info["design"] = load_toml(self.cfg_path) if self.cfg_path and Path(self.cfg_path).exists() else {}
        info["design_search"] = "geometry" if (self.kind == "parametric_tdcr") else (
            "print" if self.kind == "part" else None)
        from . import registry
        rt = registry.robot_type(info["type"])
        info["load_unit"] = rt.load_unit
        info["type_info"] = rt.public()
        proc = getattr(m, "process", None) or getattr(getattr(m, "planar", None), "process", None)
        info["process"] = proc.public() if proc is not None else None
        info["default_max"] = self._default_max()
        info["default_steps"] = self._default_steps()
        return clean(info)

    def _default_max(self):
        if self.is3d:
            return float(max(sg["max_force"] for sg in self.model.segments))
        if self.kind == "parametric_tdcr":
            return float(self.cfg.get("loads", {}).get("max_tendon_force", 30.0))
        rt = self.model.robot
        return float(self.cfg[rt.config_section].get(rt.max_load_key, rt.default_max_load))

    def _default_steps(self):
        if self.kind in ("parametric_tdcr", "tdcr3d"):
            return int(self.cfg.get("loads", {}).get("steps", 25))
        return int(self.cfg["loads"].get("steps", 25))

    # ------------------------------------------------------------ sweep
    def _sweep(self, job, max_load, steps, opts=None):
        if self.model is None:
            raise RuntimeError("open a model first")
        n = int(steps or self._default_steps())
        vmax = float(max_load or self._default_max())
        print(f"Load sweep 0 -> {vmax:g} in {n} steps")
        with prog.stage(0.0, 0.85, "Sweeping loads"):
            if self.is3d:
                o = self.run_opts = dict(opts or {})
                seg = o.get("segment")
                print(f"Bending direction {float(o.get('direction', 0)):g} deg, "
                      + (f"segment {int(seg) + 1}" if seg is not None else "all segments")
                      + (f", payload {float(o.get('payload', 0)):g} g" if o.get("payload") else ""))
                sw = self.model.sweep_result(F_max=vmax, steps=n, direction_deg=float(o.get("direction", 0.0)),
                                             segment=None if seg is None else int(seg),
                                             payload_g=float(o.get("payload") or 0.0), verbose=True)
            elif self.kind == "parametric_tdcr":
                sw = self.model.sweep(F_max=vmax, steps=n, verbose=True)
            else:
                sw = self.study.sweep(max_load=vmax, steps=n, verbose=True)
        if not sw.steps:
            raise RuntimeError("no equilibrium found even at the first load step")
        extra = {}
        if self.is3d:
            o = self.run_opts
            stiff = lambda F: self.model.tip_stiffness(F, float(o.get("direction", 0.0)),  # noqa: E731
                                                       None if o.get("segment") is None else int(o["segment"]))
        else:
            stiff = self.model.tip_stiffness if self.kind == "parametric_tdcr" else self.study.tip_stiffness
        g = sw.limits.get("governing")
        try:
            with prog.stage(0.85, 0.93, "Tip stiffness, unloaded"):
                extra["k0"] = stiff(0.0)
            if g:
                with prog.stage(0.93, 1.0, "Tip stiffness at the limit"):
                    extra["k_lim"] = stiff(sw.limits[g]["load"])
        except Exception as e:  # noqa
            print(f"(tip stiffness not computed: {e})")
        if self.kind == "part" and self.model.type == "pneumatic" and g:
            try:
                extra["blocked_force"] = self.study.blocked_force(sw.limits[g]["load"])
            except Exception:
                pass
        from .fatigue import life_curve
        extra["cycles"] = [c["cycles"] for c in life_curve(sw.steps)]
        extra["cycles_where"] = [c["where"] for c in life_curve(sw.steps)]
        with self.lock:
            self.sweep = sw
            self.sweep_extra = extra
            self._views = {}
        if g:
            G = sw.limits[g]
            print(f"Governing limit: {G['label']} at {G['load']:.3g} {sw.load_unit} -> "
                  f"max usable angle {G['angle']:.1f} deg ({G.get('where', '')})")
        return self.sweep_payload()

    def run(self, max_load=None, steps=None, opts=None):
        return self.start_job("sweep", self._sweep, max_load, steps, opts)

    def sweep_payload(self):
        sw, rod = self.sweep, self.model.rod
        info_segs = []
        L = rod.length
        segmax = max(L / 300.0, 0.4)
        for i, el in enumerate(rod.elements):
            n = max(1, int(math.ceil((el.s1 - el.s0) / segmax)))
            for j in range(n):
                a = el.s0 + j * (el.s1 - el.s0) / n
                info_segs.append((a, a + (el.s1 - el.s0) / n, i))
        smid = np.array([0.5 * (a + b) for a, b, _ in info_segs])
        segel = np.array([e for _, _, e in info_segs])
        modes = sorted(set(MODES) | set(EXTRA_MODES))
        mode_ix = {m: i for i, m in enumerate(modes)}
        frames = []
        for st in sw.steps:
            sol, a = st.sol, st.assess
            x = np.interp(smid, sol.s, sol.x)
            y = np.interp(smid, sol.s, sol.y)
            th = np.interp(smid, sol.s, sol.theta)
            is3 = np.ndim(getattr(sol, "u", None)) == 2
            # per integration point: utilisation max over modes
            npts = len(sol.s_mid)
            U = np.zeros(npts); Mi = np.full(npts, -1)
            for m, u in a.util.items():
                u = np.nan_to_num(np.asarray(u, float))
                better = u > U
                U[better] = u[better]; Mi[better] = mode_ix.get(m, -1)
            e0 = np.zeros(len(smid)); kp = np.zeros(len(smid)); us = np.zeros(len(smid))
            ms = np.full(len(smid), -1); tf = np.zeros(len(smid)); k1 = np.zeros(len(smid))
            elem = np.asarray(sol.elem)
            for k, (s_c, ei) in enumerate(zip(smid, segel)):
                idx = np.nonzero(elem == ei)[0]
                if len(idx) == 0:
                    idx = np.array([int(np.argmin(np.abs(sol.s_mid - s_c)))])
                j = idx[int(np.argmin(np.abs(sol.s_mid[idx] - s_c)))]
                if is3:
                    e0[k], kp[k], k1[k] = sol.eps0[j], sol.u[j, 1], sol.u[j, 0]
                else:
                    e0[k], kp[k] = sol.eps0[j], sol.kappa[j]
                us[k], ms[k] = U[j], Mi[j]
                if len(sol.tendon_force):
                    tf[k] = np.max(sol.tendon_force[j])
            mu = a.max_util()
            gm, gu = a.governing()
            frames.append({"x": np.round(x, 4), "y": np.round(y, 4), "th": np.round(th, 5),
                           "e0": np.round(e0, 6), "k": np.round(kp, 6), "u": np.round(us, 4), "m": ms,
                           "tf": np.round(tf, 4),
                           "cx": np.round(sol.x[:: max(1, len(sol.x) // 300)], 4),
                           "cy": np.round(sol.y[:: max(1, len(sol.y) // 300)], 4),
                           "load": st.load, "angle": st.angle, "tip": st.tip, "contact": st.contact,
                           "contact_where": st.contact_where, "gov": [gm, gu],
                           "maxutil": {k: list(v) for k, v in mu.items()}})
            if is3:
                # full pose at the render segments: position and frame (columns d1 d2 d3)
                r3 = np.stack([np.interp(smid, sol.s, sol.r[:, c]) for c in range(3)], axis=1)
                Rf = np.stack([np.interp(smid, sol.s, sol.R[:, a_, b_]) for b_ in range(3) for a_ in range(3)], axis=1)
                fr = frames[-1]
                fr.update(r=np.round(r3.ravel(), 4), R=np.round(Rf.ravel(), 5), k1=np.round(k1, 6),
                          cz=np.round(sol.r[:: max(1, len(sol.s) // 300), 2], 4),
                          bend_dir=sol.bend_direction_deg, twist=sol.twist_deg)
        curves = sw.util_curves()
        lim = {k: v for k, v in sw.limits.items() if k != "governing"}
        return clean({"load_name": sw.load_name, "unit": sw.load_unit, "loads": sw.loads, "angles": sw.angles,
                      "modes": modes, "mode_labels": {m: MODE_LABEL.get(m, m) for m in modes},
                      "curves": curves, "limits": lim, "governing": sw.limits.get("governing"),
                      "warnings": sw.warnings, "frames": frames, "extra": self.sweep_extra, "is3d": self.is3d,
                      "run_opts": self.run_opts,
                      "n_seg": len(info_segs)})

    # ------------------------------------------------------------ inspection
    def section(self, step, s):
        if self.sweep is None:
            raise RuntimeError("run a sweep first")
        st = self.sweep.steps[max(0, min(int(step), len(self.sweep.steps) - 1))]
        sol, a = st.sol, st.assess
        j = int(np.argmin(np.abs(sol.s_mid - float(s))))
        el = self.model.rod.elements[sol.elem[j]]
        psi = None
        if self.is3d:
            vrod, vsol = self._view(max(0, min(int(step), len(self.sweep.steps) - 1)))
            kind = el.kind
            el = vrod.elements[j]
            el = type("E", (), {"kind": kind, "section": el.section, "meta": el.meta})()
            psi = int(vsol.psi[j])
            sol = vsol
        sec = el.section
        e0, k = float(sol.eps0[j]), float(sol.kappa[j])
        S = sec.stress_map(e0, k)
        Y = np.asarray(sec.Y, float); Z = np.asarray(sec.Z, float)
        mid = np.asarray(sec.mat_id)
        cav = np.asarray(sec.cavity_mask) if getattr(sec, "cavity_mask", None) is not None else np.zeros_like(mid, bool)
        fill = sum(f for _, f in sec.frac_maps) if sec.frac_maps else np.zeros(Y.shape)
        keep = (mid >= 0) | cav
        idx = np.nonzero(keep.ravel())[0]
        dz = float(getattr(sec, "dz", None) or np.sqrt(np.median(sec.cell)))
        step_px = 1
        while len(idx) / (step_px * step_px) > 6000:
            step_px += 1
        if step_px > 1:
            # decimate on a coarser grid
            gy = np.floor((Y.ravel()[idx] - Y.min()) / (dz * step_px)).astype(int)
            gz = np.floor((Z.ravel()[idx] - Z.min()) / (dz * step_px)).astype(int)
            _, first = np.unique(gy * 100000 + gz, return_index=True)
            idx = idx[first]
        ptsS = S.ravel()[idx]
        util = {}
        for m, u in a.util.items():
            v = float(np.nan_to_num(u[j]))
            if v > 0:
                util[m] = [v, a.detail[m][j]]
        for m, (u, d) in a.extra.items():
            util[m] = [float(u), d, "global"]
        lt = a.local_strain_top[j] if a.local_strain_top is not None else None
        lb = a.local_strain_bot[j] if a.local_strain_bot is not None else None
        return clean({"s": float(sol.s_mid[j]), "elem": int(sol.elem[j]), "kind": el.kind,
                      "eps0": e0, "kappa": k, "N": float(sol.N[j]), "M": float(sol.M[j]), "V": float(sol.V[j]),
                      "tendon_force": float(sol.tendon_force[j]) if len(sol.tendon_force) else None,
                      "px": dz * step_px, "y": np.round(Y.ravel()[idx], 3), "z": np.round(Z.ravel()[idx], 3),
                      "stress": np.round(ptsS, 4), "strain": np.round(e0 - k * Y.ravel()[idx], 5),
                      "fill": np.round(fill.ravel()[idx], 3), "mat": mid.ravel()[idx], "cav": cav.ravel()[idx],
                      "materials": [mt.name for mt in sec.materials], "util": util,
                      "local_strain_top": lt, "local_strain_bot": lb,
                      "EI0": float(getattr(sec, "EI0", float("nan"))), "EA0": float(getattr(sec, "EA0", float("nan"))),
                      "load": st.load, "unit": self.sweep.load_unit,
                      "Kt": max(float(el.meta.get("Kt_pos", 1.0)), float(el.meta.get("Kt_neg", 1.0))),
                      "psi": psi,
                      "cycles": float(a.fatigue_cycles[j]) if getattr(a, "fatigue_cycles", None) is not None else None,
                      "cycles_detail": a.fatigue_detail[j] if getattr(a, "fatigue_detail", None) is not None else ""})

    def along(self, step):
        i = max(0, min(int(step), len(self.sweep.steps) - 1))
        st = self.sweep.steps[i]
        sol, a = st.sol, st.assess
        if self.is3d:
            sol = self._view(i)[1]
        return clean({"s": sol.s_mid, "util": {m: np.nan_to_num(np.asarray(u, float)) for m, u in a.util.items()
                                               if np.nanmax(u) > 0},
                      "M": sol.M, "N": sol.N, "kappa": sol.kappa, "tendon_force": sol.tendon_force,
                      "load": st.load})

    # ------------------------------------------------------------ settings
    def _voxel_design(self):
        """A design file analysed through the part pipeline (pneumatic / model = "voxel"): its part
        settings live under [simulation.*]."""
        return self.kind == "part" and self.path is not None and str(self.path).lower().endswith(".toml")

    def _sec(self, sec):
        if self._voxel_design() and sec in ("part", "materials", "tendons", "pneumatic", "loads", "tendon"):
            return "simulation." + sec
        return sec

    def save_config(self, text=None, patch=None):
        if self.cfg_path is None:
            raise RuntimeError("no model open")
        p = Path(self.cfg_path)
        if text is None:
            text = p.read_text(encoding="utf-8") if p.exists() else ""
            for sec, kv in (patch or {}).items():
                for k, v in kv.items():
                    text = patch_toml_text(text, self._sec(sec), k, v)
        import tomllib
        tomllib.loads(text)                     # validate before writing
        p.write_text(text, encoding="utf-8")
        return {"saved": rel(p)}

    # ------------------------------------------------------------ new design from a template
    @staticmethod
    def _template_files():
        """Bundled example designs (and any in the workspace's designs folder), by file name."""
        seen = {}
        for d in [paths.RES / "designs", *DESIGN_DIRS]:
            if d.is_dir():
                for f in sorted(d.glob("*.toml")):
                    seen.setdefault(f.name, f)
        return list(seen.values())

    def templates(self):
        out = []
        for f in self._template_files():
            try:
                txt = f.read_text(encoding="utf-8")
                data = load_toml(f)
            except Exception:  # noqa
                continue
            first = next((ln.lstrip("# ").strip() for ln in txt.splitlines() if ln.startswith("#")), "")
            out.append({"file": f.name, "title": str(data.get("name") or f.stem), "description": first,
                        "type": data.get("type", "tdcr")})
        return {"templates": out}

    def new_design(self, d):
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(d.get("name") or "")).strip("_")[:60]
        if not name:
            raise ValueError("give the design a file name (letters, digits, _ and -)")
        src = next((f for f in self._template_files() if f.name == d.get("template")), None)
        if src is None:
            raise ValueError("unknown template")
        UPLOADS.mkdir(parents=True, exist_ok=True)
        dst, n = UPLOADS / f"{name}.toml", 2
        while dst.exists():
            dst, n = UPLOADS / f"{name}_{n}.toml", n + 1
        text = src.read_text(encoding="utf-8")
        text = patch_toml_text(text, "", "name", name.replace("_", " "))
        dst.write_text(text, encoding="utf-8")
        return {"path": rel(dst)}

    # ------------------------------------------------------------ tendon editor
    def _part_model(self):
        return self.model.pm if (self.kind == "part" and self.is3d) else self.model

    def _design_planar(self):
        return self.model.planar if self.is3d else self.model

    def tendon_editor(self, s=None):
        """Everything the tendon editor needs: a cross-section to click on, the detected holes, the
        current tendons (the automatic ones when none are defined yet) and the defaults."""
        if self.model is None:
            raise RuntimeError("open a model first")
        if self._robot_type() != "tdcr":
            raise ValueError("Tendons apply to tendon-driven robots; this one is " + self._robot_type())
        from . import tendons as tdn
        from .section import Section
        out = {"is3d": self.is3d, "kind": self.kind, "voxel_design": self._voxel_design()}
        if self.kind == "part":
            from .part3d import hole_list
            pm = self._part_model()
            holes = hole_list(pm)
            L = pm.length
            tc = pm.cfg["tendons"]
            ns = len(pm.thick)
            if s is None:                                  # a slice that cuts every hole
                pres = np.zeros(ns)
                for h in holes:
                    pres += h["void"].mask.any(axis=(1, 2))
                k = int(np.argmax(pres + 1e-3 * np.minimum(np.arange(ns), ns - np.arange(ns)))) if holes else ns // 2
            else:
                k = int(np.clip(np.searchsorted(pm.s_edges, float(s)) - 1, 0, ns - 1))
            tools = sorted(pm.F)
            maps = [(pm.tool_mat[t], pm.F[t][k]) for t in tools]
            sec = Section.from_maps("editor", pm.UU - pm.c_uv[0], pm.VV - pm.c_uv[1], pm.cell, maps,
                                    bin_h=min(float(np.min(pm.du)), pm.dv))
            boxes = section_boxes(sec, max_boxes=400)
            mats = [m.name for m in sec.materials]
            dflt = tdn.defaults_from(tc, tc.get("max_force", 30.0))
            dflt["knot_diameter"] = float(tc.get("knot_diameter", 2.0))
            if self.is3d:
                cur = [t.public() for t in self.model.tendons]
            else:                                          # the planar model's automatic tendon(s)
                cur = []
                for lab, v in (("main", pm.active), ("antagonist", pm.antagonist)):
                    h = next((h for h in holes if h["void"] is v), None) if v is not None else None
                    if h is not None:
                        cur.append({"name": lab, "hole": h["index"], "angle_deg": h["angle"], "radius": h["radius"],
                                    "u": h["u"], "v": h["v"], "anchor": L if h["s1"] >= L - 1.0 else h["s1"],
                                    "anchor_tip": h["s1"] >= L - 1.0, **dflt})
            out.update(axes=list(pm.uv_names), length=L, s_view=float(0.5 * (pm.s_edges[k] + pm.s_edges[k + 1])),
                       holes=[{kk: vv for kk, vv in h.items() if kk != "void"} for h in holes],
                       note="Positions are measured from the robot's centre line in the part's slice plane "
                            f"({pm.uv_names[0]} to the right, {pm.uv_names[1]} up).")
        else:
            pl = self._design_planar()
            L = float(self.model.L) if self.is3d else float(pl.L)
            td = self.cfg.get("tendons", {})
            ld = self.cfg.get("loads", {})
            dflt = tdn.defaults_from(td, ld.get("max_tendon_force", 20.0 if self.is3d else 30.0),
                                     float(td.get("hole_diameter", 1.2)))
            els = pl.rod.elements
            if s is not None:
                near = [el for el in els if el.s0 <= float(s) <= el.s1] or els[:1]
                el = near[0]
            else:                                          # widest section (a disk for disk robots)
                el = max(els[: max(1, len(els) // 2)], key=lambda e: e.section.area)
            boxes = section_boxes(el.section, max_boxes=400)
            mats = [m.name for m in el.section.materials]
            if self.is3d:
                cur = [t.public() for t in self.model.tendons]
            else:
                r = float(getattr(pl, "r_t", td.get("offset", 0.0)))
                cur = [{"name": "main", "hole": None, "angle_deg": 0.0, "radius": r, "u": r, "v": 0.0,
                        "anchor": L, "anchor_tip": True, **dflt}]
                if pl.antagonist:
                    cur.append({"name": "antagonist", "hole": None, "angle_deg": 180.0, "radius": r, "u": -r, "v": 0.0,
                                "anchor": L, "anchor_tip": True, **dflt})
            out.update(axes=["y", "z"], length=L, s_view=float(0.5 * (el.s0 + el.s1)), holes=[],
                       segments_table=bool(self.cfg.get("segments")),
                       note="Positions are measured from the robot's centre line: y is the bending direction "
                            "of a planar design, z is sideways.")
        out.update(boxes=boxes, materials=mats, tendons=cur, defaults=dflt,
                   defined=bool(self.is3d))
        return clean(out)

    def save_tendons(self, d):
        """Write the editor's tendons as [[tendon]] tables (and the defaults to [tendons]); an empty list
        returns a sliced part to the automatic planar tendon."""
        if self.model is None or self.cfg_path is None:
            raise RuntimeError("open a model first")
        import tomllib
        from . import tendons as tdn
        items = list(d.get("tendons") or [])
        dfl_in = dict(d.get("defaults") or {})
        info = self.tendon_editor()
        dflt = dict(info["defaults"])
        for k in dflt:
            if dfl_in.get(k) not in (None, ""):
                dflt[k] = float(dfl_in[k])
        if not items and self.kind != "part":
            raise ValueError("a design needs at least one tendon")
        entries = tdn.to_entries(items, dflt)
        holes = None
        if self.kind == "part":
            from .part3d import hole_list
            holes = hole_list(self._part_model())
        tdn.parse(entries, float(info["length"]), dflt, holes=holes)      # same checks as the loader
        p = Path(self.cfg_path)
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        if self.kind == "part":
            sec, maxkey = self._sec("tendons"), (self._sec("tendons"), "max_force")
        else:
            sec, maxkey = "tendons", ("loads", "max_tendon_force")
        text = patch_toml_text(text, maxkey[0], maxkey[1], dflt["max_force"])
        for k, key in (("friction_mu", "friction_mu"), ("pretension", "pretension"),
                       ("knot_diameter", "knot_diameter"), ("anchor_thickness", "tip_anchor_thickness")):
            text = patch_toml_text(text, sec, key, dflt[k])
        drop = [self._sec("tendon")]
        if self.kind != "part" and self.cfg.get("segments"):
            drop.append("segments")                    # equally spaced sets become individual tendons
            text = patch_toml_text(text, "geometry", "length", float(info["length"]))
        table = self._sec("tendon")
        new = tdn.blocks(entries).replace("[[tendon]]", f"[[{table}]]") if entries else ""
        text = tdn.replace_blocks(text, new, drop=tuple(drop))
        tomllib.loads(text)
        p.write_text(text, encoding="utf-8")
        return {"saved": rel(p), "tendons": len(entries)}

    # ------------------------------------------------------------ materials / calibration
    def materials(self):
        from .materials import load_library
        mats, inter = load_library()[:2]
        out = []
        for n, m in sorted(mats.items()):
            out.append({"name": n, "family": m.family, "shore": m.shore, "E0": m.initial_modulus(),
                        "uts": m.uts, "elong": m.elong_break, "kz_strength": m.kz_strength,
                        "kz_strain": m.kz_strain, "modulus_scale": m.modulus_scale,
                        "source": m.source, "calibrated": "@" in n and not m.pack, "pack": m.pack})
        from . import packs, registry
        return clean({"materials": out, "interfaces": {k: dict(v) for k, v in inter.items()},
                      "packs": packs.installed(), "processes": [p.public() for p in registry.processes()]})

    # ------------------------------------------------------------ robot types, processes, material packs
    @staticmethod
    def types():
        from . import registry
        return clean({"robot_types": [r.public() for r in registry.robot_types()],
                      "part_types": registry.part_types(),
                      "processes": [p.public() for p in registry.processes()]})

    @staticmethod
    def packs_import(filename, data: bytes):
        from . import packs
        try:
            return {"ok": True, **packs.install(data, Path(filename).name)}
        except packs.PackError as e:
            return {"ok": False, "error": str(e), **e.report}

    @classmethod
    def packs_import_path(cls, d):
        """Install a pack that is already in the workspace or bundled (e.g. examples/packs/...)."""
        p = safe_path(str(d.get("path", "")))
        return cls.packs_import(p.name, p.read_bytes())

    @staticmethod
    def packs_remove(d):
        from . import packs
        return packs.remove(str(d.get("name", "")))

    @staticmethod
    def packs_export(d):
        from . import packs
        text = packs.export(d.get("materials") or [], str(d.get("name", "")), str(d.get("description", "")),
                            str(d.get("author", "")), str(d.get("version", "1")), d.get("processes") or [])
        out = RESULTS / "packs"
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{packs._slug(str(d.get('name', 'pack')))}.toml"
        f.write_text(text, encoding="utf-8")
        return {"path": rel(f), "file": str(f), "name": f.name}

    def _csv(self, header, rows):
        f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="")
        f.write(",".join(header) + "\n")
        for r in rows:
            f.write(",".join(str(v) for v in r) + "\n")
        f.close()
        return f.name

    def calibrate(self, kind, d):
        from . import calibrate as C

        def go(job):
            if kind == "tensile":
                rows = [r for r in d["rows"] if r[0] not in ("", None) and r[1] not in ("", None)]
                csv = self._csv(["strain", "stress_mpa"], rows)
                name = C.tensile(csv, d["material"], d["tag"], d.get("orientation", "xy"))
                return {"material": name}
            if kind == "bending":
                if self.path is None:
                    raise RuntimeError("open the printed robot's file first")
                rows = [r for r in d["rows"] if r[0] not in ("", None) and r[1] not in ("", None)]
                csv = self._csv(["load", "angle_deg"], rows)
                r = C.fit_bending(safe_path(self.path), csv, d["tag"],
                                  str(self.cfg_path) if self.kind == "part" else None, bool(d.get("fit_friction")))
                return r
            if kind == "failure":
                name = C.fit_failure(safe_path(self.path), float(d["load"]), d["mode"], d["tag"],
                                     str(self.cfg_path) if self.kind == "part" else None)
                return {"material": name}
            if kind == "interface":
                csv = self._csv(["bond_strength_mpa"], [[v] for v in d["values"] if v not in ("", None)])
                return {"interface": C.interface(csv, d.get("soft", "TPU"), d["stiff"])}
            if kind == "creep":
                if self.path is None:
                    raise RuntimeError("open the printed robot's file first")
                rows = [r for r in d["rows"] if r[0] not in ("", None) and r[1] not in ("", None)]
                csv = self._csv(["time_s", "angle_deg"], rows)
                return C.fit_creep(safe_path(self.path), csv, float(d["load"]), d["tag"],
                                   str(self.cfg_path) if self.kind == "part" else None)
            if kind == "fatigue":
                if self.path is None:
                    raise RuntimeError("open the printed robot's file first")
                return C.fit_fatigue(safe_path(self.path), float(d["load"]), float(d["cycles"]), d["tag"],
                                     str(self.cfg_path) if self.kind == "part" else None)
            raise ValueError(kind)
        def run(job):
            with prog.stage(0.0, 1.0, f"Fitting {kind} calibration", indeterminate=True):
                return clean(go(job))
        return self.start_job("calibrate-" + kind, run)

    # ------------------------------------------------------------ creep / workspace / inverse design
    def _held(self, load):
        """(rod, solve) at a constant load with the current run options."""
        if self.is3d:
            o = self.run_opts
            act = self.model.actuation(load, float(o.get("direction", 0.0)),
                                       None if o.get("segment") is None else int(o["segment"]))
            pl = float(o.get("payload") or 0.0)
            return self.model.rod, (lambda: self.model.solve(act, pl))
        lc = self.model.load_case(load) if self.kind == "parametric_tdcr" else self.study.load_case(load)
        return self.model.rod, (lambda: self.model.rod.solve(lc))

    def _evaluator(self):
        if self.is3d:
            return lambda sol: self.model.assess(sol)[0]
        from .failure import evaluate
        rod, ctx = self.model.rod, self.model.ctx
        return lambda sol: evaluate(rod, sol, ctx)          # body failure modes (anchor checks need the load)

    def creep_run(self, d):
        from .creep import creep_response, HOLD_TIMES, HOLD_LABELS
        if self.model is None:
            raise RuntimeError("open a model first")
        load = float(d.get("load") or 0.0)
        if load <= 0:
            raise ValueError("give the held load (> 0)")
        unit = "N" if self._robot_type() == "tdcr" else "kPa"

        def go(job):
            print(f"Creep: holding {load:g} {unit} for 10 s ... 1 week")
            rod, solve = self._held(load)
            ev = self._evaluator()
            rows = []
            for k, (t, lb) in enumerate(zip(HOLD_TIMES, HOLD_LABELS)):
                r = creep_response(rod, solve, [t], ev)[0]
                r["label"] = lb
                rows.append(r)
                prog.step(k + 1, len(HOLD_TIMES), f"Creep after {lb}")
                print(f"  after {lb:>7}: " + (f"{r['angle']:.1f} deg, max util {r.get('util', float('nan')):.2f}"
                                              if r["ok"] else "no equilibrium"))
            a0 = rows[0]["angle"] if rows and rows[0]["ok"] else None
            for r in rows:
                r["drift_deg"] = (r["angle"] - a0) if (a0 is not None and r["ok"]) else None
                r["governing_label"] = MODE_LABEL.get(r.get("governing"), r.get("governing") or "")
            mats = sorted({(m.name, m.creep_C) for m in __import__("softrobot_sim.creep", fromlist=["x"]).model_materials(rod)})
            return clean({"load": load, "unit": unit, "rows": rows,
                          "materials": [{"name": n, "creep_C": c} for n, c in mats]})
        return self.start_job("creep", go)

    def workspace_run(self, d):
        from .tdcr3d import plot_workspace
        if not self.is3d:
            raise RuntimeError("the workspace map needs a 3-D / multi-segment design (type = \"tdcr3d\")")
        n = int(d.get("samples") or self.cfg.get("workspace", {}).get("samples", 150))
        pl = float(d.get("payload") if d.get("payload") not in (None, "") else
                   self.cfg.get("loads", {}).get("payload_g", 0.0))

        self.cancel = False

        def go(job):
            print(f"Workspace: {n} samples" + (f", payload {pl:g} g" if pl else ""))
            from . import parallel
            # worker processes rebuild the model from its file (a study variant exists only here: one core)
            setup = (parallel.rebuild_model, (str(safe_path(self.path)), None, None)) if self.variant is None else None
            with prog.stage(0.0, 0.97, f"Workspace: {n} poses"):
                ws = self.model.workspace(samples=n, payload_g=pl, log=print, setup=setup,
                                          cancelled=lambda: self.cancel)
            name = Path(self.path).name.split(".")[0]
            out = RESULTS / name
            out.mkdir(parents=True, exist_ok=True)
            png = plot_workspace(ws, out / "workspace.png", title=self.model.name)
            (out / "workspace.json").write_text(json.dumps(clean(ws)), encoding="utf-8")
            self.workspace_result = ws
            pts = [dict(tip=p["tip"], util=p["util"], gov=p["governing"], stiffness=p.get("stiffness"),
                        act=p["actuation"]) for p in ws["points"] if p.get("ok") and "tip" in p]
            sm = ws["summary"]
            print(f"Reach {sm['reach_mm']:.1f} mm; {sm['safe']}/{sm['converged']} poses without failure")
            return clean({"summary": sm, "points": pts, "image": rel(png) + f"?t={time.time():.0f}" if png else None,
                          "json": rel(out / "workspace.json")})
        return self.start_job("workspace", go)

    def design_run(self, d):
        from .inverse_design import optimize_geometry, optimize_print, summary_lines, design_to_toml
        if self.model is None:
            raise RuntimeError("open a model first")
        targets = {k: (float(d[k]) if d.get(k) not in (None, "") else None)
                   for k in ("target_angle", "max_force", "min_stiffness", "safety_factor", "min_cycles")}
        targets["objective"] = d.get("objective") or "stiffness"
        if not targets["target_angle"]:
            raise ValueError("give a target bend angle")
        self.cancel = False
        keep = ("params", "label", "feasible", "violation", "reasons", "load_for_target", "util_at_target",
                "cycles_at_target", "max_angle", "k0", "mass_g", "governing", "stage", "unit", "id", "ok")

        def go(job):
            if self.kind == "parametric_tdcr":
                budget = int(d.get("budget") or 45)
                n_init = max(6, budget * 4 // 9)
                res = optimize_geometry(self.cfg, targets, n_init=n_init, n_refine=budget - n_init - 1,
                                        log=print, cancelled=lambda: self.cancel)
                name = Path(self.path).name.split(".")[0].replace("_optimized", "")
                UPLOADS.mkdir(exist_ok=True)
                opt = UPLOADS / f"{name}_optimized.toml"
                dd = dict(res["best_design"])
                dd["name"] = str(dd.get("name", name)).replace(" (optimised)", "") + " (optimised)"
                opt.write_text("# Written by the inverse design tool\n# " + "\n# ".join(summary_lines(res))
                               + "\n\n" + design_to_toml(dd), encoding="utf-8")
                res["file"] = rel(opt)
            elif self.kind == "part":
                vm = self.model.vm if (self.variant is None or self._base_vm is None) else self._base_vm
                self._base_vm = vm
                res = optimize_print(vm, self.cfg, targets,
                                     patterns=d.get("patterns") or ("grid", "gyroid", "honeycomb"),
                                     infill_pcts=[float(x) for x in (d.get("infill") or (10, 20, 35, 60))],
                                     wall_loops=[int(x) for x in (d.get("walls") or (1, 2, 3))],
                                     cancelled=lambda: self.cancel, log=print)
                res["file"] = None
            else:
                raise RuntimeError("inverse design works on parametric TDCR designs (geometry) and on opened "
                                   "parts (print settings); 3-D multi-segment designs are not supported yet")
            lines = summary_lines(res)
            print("\n".join(lines))
            out = {"mode": res["mode"], "targets": res["targets"], "summary": lines, "file": res["file"],
                   "candidates": [{k: c.get(k) for k in keep if k in c} for c in res["candidates"]],
                   "variables": res.get("variables")}
            self.design_result = clean(out)
            return self.design_result
        return self.start_job("design", go)

    def report(self):
        from .report import write_report
        if self.sweep is None:
            raise RuntimeError("run a sweep first")

        def go(job):
            name = Path(self.path).name.split(".")[0]
            out = RESULTS / name
            out.mkdir(parents=True, exist_ok=True)
            title = (f"TDCR (parametric) - {name}" if self.kind == "parametric_tdcr" else
                     f"3-D TDCR - {name}" if self.is3d else
                     f"{'Pneumatic actuator' if self.model.type == 'pneumatic' else 'TDCR'} - {name}")
            extra = []
            if self.study is not None and self.study.pneu is not None:
                extra += ["## Chambers (measured from the part)", "```", self.study.pneu.describe(), "```", ""]
            with prog.stage(0.0, 1.0, "Drawing figures and writing the report", indeterminate=True):
                rep = write_report(self.sweep, self.model, out, title, extra_lines=extra)
            print(f"Report written: {rep}")
            return {"report": rel(rep), "folder": rel(out),
                    "images": [rel(p) for p in sorted(out.glob("*.png"))]}
        return self.start_job("report", go)

    def export_stl(self):
        from .geometry.voxel import export_stl
        if self.kind != "part":
            raise RuntimeError("STL export works for voxel/part models (pneumatic designs, files)")

        def go(job):
            name = Path(self.path).name.split(".")[0]
            out = RESULTS / name
            out.mkdir(parents=True, exist_ok=True)
            vm = self.model.vm
            files = []
            for t in prog.each(sorted(vm.frac), lambda i, n: f"Writing STL {i + 1} of {n}"):
                fn = out / f"{name}_extruder{t+1}_{vm.tool_material.get(t, 'mat')}.stl"
                n = export_stl(vm, fn, tool=t)
                print(f"wrote {fn.name} ({n} triangles)")
                files.append(rel(fn))
            return {"files": files}
        return self.start_job("export", go)


    # ------------------------------------------------------------ print-settings study (virtual slicer)
    def study_info(self):
        from .infill import VIRTUAL_PATTERNS, PATTERNS
        from .geometry.virtual_slicer import defaults_from
        if self.model is None:
            return {"available": False, "reason": "Open a part first."}
        if self.kind != "part":
            return {"available": False, "reason": "The parametric beam TDCR has no printed geometry. Open a sliced "
                    "file, an STL/3MF, or export this design as STL and open that."}
        vm = getattr(self, "_base_vm", None) or self.model.vm
        d = defaults_from(vm)
        return clean({"available": True, "source_kind": vm.kind, "defaults": d,
                      "patterns": [{"id": p, "label": PATTERNS[p][0], "structure": PATTERNS[p][1]}
                                   for p in VIRTUAL_PATTERNS],
                      "max_load": self._default_max(), "unit": "N" if self.model.type == "tdcr" else "kPa",
                      "type": self.model.type, "results": self.study_results})

    def study_run(self, d):
        from .print_study import run_study, variant_list
        if self.model is None or self.kind != "part":
            raise RuntimeError(self.study_info().get("reason", "no part model"))
        variants = variant_list(d.get("patterns") or ["grid"], d.get("infill") or [15], d.get("walls") or [2])
        if len(variants) > 120:
            raise ValueError(f"{len(variants)} combinations - limit is 120, narrow the lists")
        vm = self.model.vm if (self.variant is None or self._base_vm is None) else self._base_vm
        cfg = self.cfg
        self._base_vm = vm
        self.cancel = False
        max_load = float(d.get("max_load") or self._default_max())
        steps = int(d.get("steps") or 12)
        target = float(d["target_angle"]) if d.get("target_angle") not in (None, "") else None

        def go(job):
            print(f"Print-settings study: {len(variants)} variants, load 0 -> {max_load:g}, {steps} steps")
            res = run_study(vm, cfg, variants, max_load, steps, target, include_sliced=bool(d.get("baseline", True)),
                            cancelled=lambda: self.cancel, on_result=lambda r: job.partial.append(r))
            self.study_results = clean(res)
            return {"results": self.study_results, "max_load": max_load, "target_angle": target}
        return self.start_job("study", go)

    def study_cancel(self):
        self.cancel = True
        return {"ok": True}

    def study_load(self, d):
        """Make a study variant the current model (viewer, inspector) and sweep it."""
        from .geometry.virtual_slicer import reslice
        from .infill import label as plabel

        def go(job):
            vm0 = getattr(self, "_base_vm", None) or self.model.vm
            if d.get("kind") == "sliced" or not d.get("pattern"):
                vm, label = vm0, None
            else:
                vm = reslice(vm0, wall_loops=int(d["wall_loops"]), infill_pct=float(d["infill_pct"]),
                             pattern=d["pattern"])
                w = int(d['wall_loops'])
                label = f"{plabel(d['pattern'])} {float(d['infill_pct']):g}% · {w} wall{'s' if w != 1 else ''} (virtual)"
            print(f"Building {label or 'as-sliced model'} ...")
            from .part3d import build_part_models
            with prog.stage(0.0, 0.4, "Building the variant"):
                model, study = build_part_models(PartModel(vm, self.cfg))
            with self.lock:
                self.model, self.study, self.sweep, self.sweep_extra = model, study, None, {}
                self.variant = label
                self._base_vm = vm0
            info = self.model_info()
            with prog.stage(0.4, 1.0, "Sweeping loads"):
                self._sweep(job, d.get("max_load"), d.get("steps"))
            return {"model": info, "sweep": self.sweep_payload()}
        return self.start_job("load-variant", go)


# ---------------------------------------------------------------------- verification summary (Help menu)
def validation_summary():
    """Headline numbers of every check in validation/ (written by the scripts there), for the UI."""
    vdir = paths.VALIDATION

    def load(name):
        f = vdir / name
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:                                   # noqa: BLE001 - missing / not yet run
            return None

    out = []
    a = load("results_analytic.json")
    if a:
        n_ok = sum(1 for r in a if r.get("ok"))
        out.append(dict(id="A", title="Analytic solutions", script="validation/verify_analytic.py",
                        status="pass" if n_ok == len(a) else "fail",
                        summary=f"{n_ok}/{len(a)} checks pass, max error {100 * max(abs(r['rel_error']) for r in a):.3f} %",
                        rows=[[r["case"], f"{r['model']:.5g}", f"{r['reference']:.5g}", f"{100 * r['rel_error']:+.3f} %"]
                              for r in a], cols=["case", "model", "reference", "error"]))
    c = load("coli/results.json")
    if c:
        m, pp = c["model"], c["paper"]
        ds = m["slope_N_per_mm_0_to_contact"] / pp["slope_N_per_mm"] - 1
        out.append(dict(id="B1", title="CoLI printed TDCR (PLA disks + TPU 95A joints, sliced .gcode.3mf)",
                        script="validation/validate_coli.py", image="validation/coli/coli_validation.png",
                        status="pass" if abs(ds) < 0.15 else "warn",
                        summary=f"tendon stiffness {m['slope_N_per_mm_0_to_contact']:.2f} N/mm vs paper "
                                f"{pp['slope_N_per_mm']} N/mm ({100 * ds:+.0f} %); joint closes at "
                                f"{m['contact_deg_per_joint']:.1f}° vs {pp['contact_deg_per_joint']}°",
                        cols=["quantity", "simulator", "paper"],
                        rows=[["tendon force / pull, before contact", f"{m['slope_N_per_mm_0_to_contact']:.2f} N/mm",
                               f"{pp['slope_N_per_mm']} N/mm"],
                              ["bend per joint at contact", f"{m['contact_deg_per_joint']:.1f}°",
                               f"{pp['contact_deg_per_joint']}°"]]))
    g = load("gallup/results.json")
    if g:
        rows = []
        for sid in ("15", "1"):
            r = g.get(sid)
            if r:
                lib = r["library 12 MPa"]
                rows.append([f"specimen {sid}", f"{lib['Z']:.4f}", f"{r['paper_Z']['MEB']}", f"{r['paper_Z']['FEA']}",
                             f"{100 * lib['max_load_deflection_error']:+.1f} %"])
        out.append(dict(id="B2", title="Printed NinjaFlex 85A cantilevers, large deflection (Gallup et al. 2023)",
                        script="validation/validate_gallup.py", image="validation/gallup/gallup_validation.png",
                        status="pass", summary="tip-path error Z within the range of the authors' own FEA / beam models",
                        cols=["case", "Z simulator", "Z paper MEB", "Z paper FEA", "deflection at max load"], rows=rows))
    e = load("results_pyelastica.json")
    if e and e.get("rows"):
        rows, worst = [], 0.0
        for r in e["rows"]:
            ours, ref = r["ours_profile"]["tip_deg"], r["pyelastica"]["tip_deg"]
            worst = max(worst, abs(ours - ref))
            rows.append([f"{r['F']:g} N", f"{ours:.2f}°", f"{ref:.2f}°", f"{ours - ref:+.2f}°"])
        out.append(dict(id="C", title="Independent rod code (PyElastica, Cosserat dynamics) on the CoLI stiffness profile",
                        script="validation/crosscheck_pyelastica.py",
                        status="pass" if worst < 2.0 else "warn",
                        summary=f"largest tip-angle difference {worst:.2f}°",
                        cols=["tendon force", "simulator", "PyElastica", "difference"], rows=rows))
    return {"checks": out, "doc": "docs/VALIDATION.md"}
