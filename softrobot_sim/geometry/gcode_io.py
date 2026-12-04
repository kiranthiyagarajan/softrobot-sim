"""
G-code reader for FDM toolpaths (Bambu Studio, OrcaSlicer, PrusaSlicer, Cura, generic).

Produces, per layer, every extruding segment with its tool (extruder),
feature category (wall / infill / solid / support / ignore) and the *actual*
bead width computed from the extruded filament volume:

    bead area  A = E * pi*(d_f/2)^2 / L          (L = segment length)
    stadium    A = (w - h)*h + pi*h^2/4    ->    w = (A - pi*h^2/4)/h + h

so under/over-extrusion, flow ratio and line-width settings show up directly in
the reconstructed cross-sections.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import progress as prog

# feature-name -> category
_FEATURE_MAP = [
    (("outer wall", "external perimeter", "wall-outer", "overhang wall", "overhang perimeter",
      "inner wall", "perimeter", "wall-inner", "wall"), "wall"),
    (("sparse infill", "internal infill", "fill", "infill"), "infill"),
    (("solid infill", "internal solid infill", "top surface", "bottom surface", "top solid infill",
      "bottom solid infill", "skin", "bridge", "gap infill", "gap fill", "ironing", "internal bridge"), "solid"),
    (("support", "support interface", "support material", "support transition", "tree support"), "support"),
    (("skirt", "brim", "prime tower", "wipe tower", "purge", "custom", "flush", "prime-tower",
      "wipe", "nozzle cleaning"), "ignore"),
]


def feature_category(name: str) -> str:
    n = name.strip().lower()
    # order matters: check ignore/support first for names like "support interface"
    for keys, cat in (_FEATURE_MAP[4], _FEATURE_MAP[3], _FEATURE_MAP[2], _FEATURE_MAP[0], _FEATURE_MAP[1]):
        for k in keys:
            if n == k or n.startswith(k) or k in n:
                return cat
    return "unknown"


@dataclass
class Layer:
    z: float
    h: float
    seg: np.ndarray          # (n, 4) x0 y0 x1 y1
    width: np.ndarray        # (n,)
    tool: np.ndarray         # (n,) int
    cat: np.ndarray          # (n,) object array of category strings
    obj: np.ndarray          # (n,) object id (int index into GcodeModel.objects)


@dataclass
class GcodeModel:
    layers: list
    settings: dict
    objects: list
    tools_used: list
    flavor: str = "generic"
    source: str = ""
    warnings: list = field(default_factory=list)

    def bbox(self, cats=("wall", "infill", "solid", "unknown")):
        xs, ys = [], []
        for L in self.layers:
            m = np.isin(L.cat, cats)
            if m.any():
                s = L.seg[m]
                xs += [s[:, 0].min(), s[:, 2].min(), s[:, 0].max(), s[:, 2].max()]
                ys += [s[:, 1].min(), s[:, 3].min(), s[:, 1].max(), s[:, 3].max()]
        return min(xs), max(xs), min(ys), max(ys)


_num = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_word = re.compile(r"([A-Za-z])(" + _num + ")")
_setting = re.compile(r"^;\s*([A-Za-z_][\w \-\.\[\]]*?)\s*[=:]\s*(.*)$")


def _parse_settings_line(line, settings):
    m = _setting.match(line)
    if m:
        k = m.group(1).strip().lower().replace(" ", "_")
        v = m.group(2).strip()
        if k and k not in settings:
            settings[k] = v


def _is_file(p) -> bool:
    """True if `p` names an existing file. G-code text is never treated as a path: on macOS/Linux
    stat() on it raises "File name too long" instead of returning False."""
    if isinstance(p, str) and ("\n" in p or len(p) > 1024):
        return False
    try:
        return Path(p).is_file()
    except (OSError, ValueError):
        return False


def read_gcode(path_or_text, name="") -> GcodeModel:
    if isinstance(path_or_text, (str, Path)) and _is_file(path_or_text):
        text = Path(path_or_text).read_text(errors="replace")
        name = name or str(path_or_text)
    else:
        text = str(path_or_text)
    lines = text.splitlines()

    settings = {}
    flavor = "generic"
    head = "\n".join(lines[:60]).lower()
    if "bambustudio" in head or "bambu" in head:
        flavor = "bambu"
    elif "orcaslicer" in head:
        flavor = "orca"
    elif "prusaslicer" in head or "superslicer" in head:
        flavor = "prusa"
    elif ";flavor:" in head or "cura" in head:
        flavor = "cura"

    # Cura stores settings as an escaped blob in ;SETTING_3 lines
    cura_blob = "".join(l[len(";SETTING_3 "):] for l in lines if l.startswith(";SETTING_3 "))
    if cura_blob:
        blob = cura_blob.replace("\\\\n", "\n").replace("\\n", "\n")
        for m in re.finditer(r"([a-z_0-9]+)\s*=\s*([^\n\"]+)", blob):
            settings.setdefault(m.group(1).lower(), m.group(2).strip())

    # state
    x = y = z = 0.0
    e = 0.0
    abs_xyz = True
    abs_e = True
    tool = 0
    cur_feat = "unknown"
    cur_cat = feature_category(cur_feat)     # category of the current feature (worked out once per marker)
    cur_obj = 0
    objects = ["(unnamed)"]
    obj_index = {"(unnamed)": 0}
    layer_h_hint = None
    filament_d = None

    in_toolchange = False
    segs, widths, tools, cats, objs, zs = [], [], [], [], [], []
    hint_h = []
    tools_used = set()

    def set_obj(nm):
        nonlocal cur_obj
        nm = nm.strip() or "(unnamed)"
        if nm not in obj_index:
            obj_index[nm] = len(objects)
            objects.append(nm)
        cur_obj = obj_index[nm]

    nlines = len(lines)
    for i_line, raw in enumerate(lines):
        if not i_line & 0x3FFF:
            prog.update(i_line / nlines, "Reading toolpaths")
        line = raw.strip()
        if not line:
            continue
        if line[0] == ";":
            low = line.lower()
            # feature markers
            if low.startswith(";type:"):
                cur_feat = line[6:].strip(); cur_cat = feature_category(cur_feat); continue
            if low.startswith("; feature:"):
                cur_feat = line[10:].strip(); cur_cat = feature_category(cur_feat); continue
            if low.startswith(";mesh:"):
                set_obj(line[6:]); continue
            if low.startswith("; printing object") or low.startswith(";printing object"):
                set_obj(line.split("object", 1)[1].split(" id:")[0]); continue
            if "start printing object" in low:
                mm = re.search(r"label id:\s*(\S+)", line)
                set_obj("label_" + (mm.group(1) if mm else "?")); continue
            if "stop printing object" in low:
                cur_obj = 0; continue
            if low.startswith("; layer_height:") or low.startswith(";height:"):
                try:
                    layer_h_hint = float(line.split(":", 1)[1])
                except ValueError:
                    pass
                continue
            _parse_settings_line(line, settings)
            continue
        if line.startswith("EXCLUDE_OBJECT_START"):
            mm = re.search(r"NAME=(\S+)", line)
            set_obj(mm.group(1) if mm else "?"); continue
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        c0 = code.split(None, 1)[0].upper()
        if c0[0] == "T" and c0[1:].isdigit():
            tool = int(c0[1:]); continue
        # Bambu tool-change block (purge at the chute): ignore extrusion inside it
        if c0 == "M620" and " S" in code.upper():
            in_toolchange = True; continue
        if c0 == "M621":
            in_toolchange = False; continue
        if in_toolchange and c0 in ("G1", "G0", "G2", "G3"):
            # still track position / E
            w = {k.upper(): float(v) for k, v in _word.findall(code[len(c0):])}
            if "X" in w: x = w["X"] if abs_xyz else x + w["X"]
            if "Y" in w: y = w["Y"] if abs_xyz else y + w["Y"]
            if "Z" in w: z = w["Z"] if abs_xyz else z + w["Z"]
            if "E" in w: e = w["E"] if abs_e else e + w["E"]
            continue
        if c0 == "G90":
            abs_xyz = True; continue
        if c0 == "G91":
            abs_xyz = False; continue
        if c0 == "M82":
            abs_e = True; continue
        if c0 == "M83":
            abs_e = False; continue
        if c0 == "G92":
            for k, v in _word.findall(code[3:]):
                k = k.upper()
                if k == "E": e = float(v)
                elif k == "X": x = float(v)
                elif k == "Y": y = float(v)
                elif k == "Z": z = float(v)
            continue
        if c0 not in ("G0", "G1", "G2", "G3", "G00", "G01", "G02", "G03"):
            continue
        w = {k.upper(): float(v) for k, v in _word.findall(code[len(c0):])}
        nx = (w["X"] if abs_xyz else x + w["X"]) if "X" in w else x
        ny = (w["Y"] if abs_xyz else y + w["Y"]) if "Y" in w else y
        nz = (w["Z"] if abs_xyz else z + w["Z"]) if "Z" in w else z
        de = 0.0
        if "E" in w:
            de = (w["E"] - e) if abs_e else w["E"]
            e = w["E"] if abs_e else e + w["E"]
        if de > 0 and (nx != x or ny != y) and abs(nz - z) < 1e-6:
            if c0 in ("G2", "G3", "G02", "G03") and ("I" in w or "J" in w):
                cx, cy = x + w.get("I", 0.0), y + w.get("J", 0.0)
                r = math.hypot(x - cx, y - cy)
                a0 = math.atan2(y - cy, x - cx)
                a1 = math.atan2(ny - cy, nx - cx)
                cw = c0 in ("G2", "G02")
                da = a1 - a0
                if cw and da >= 0: da -= 2 * math.pi
                if not cw and da <= 0: da += 2 * math.pi
                n = max(2, int(abs(da) * r / 0.2) + 1)
                angs = a0 + da * np.linspace(0, 1, n + 1)
                px, py = cx + r * np.cos(angs), cy + r * np.sin(angs)
                Ltot = abs(da) * r
                for i in range(n):
                    L = math.hypot(px[i + 1] - px[i], py[i + 1] - py[i])
                    segs.append((px[i], py[i], px[i + 1], py[i + 1]))
                    widths.append(de * L / max(Ltot, 1e-9))  # store dE for now
                    tools.append(tool); cats.append(cur_cat); objs.append(cur_obj)
                    zs.append(nz); hint_h.append(layer_h_hint or 0.0)
            else:
                segs.append((x, y, nx, ny)); widths.append(de)
                tools.append(tool); cats.append(cur_cat); objs.append(cur_obj)
                zs.append(nz); hint_h.append(layer_h_hint or 0.0)
            tools_used.add(tool)
        x, y, z = nx, ny, nz

    if not segs:
        raise ValueError("no extrusion moves found in G-code")

    seg = np.array(segs, float)
    dE = np.array(widths, float)
    tools = np.array(tools, int)
    cats = np.array(cats, dtype=object)
    objs = np.array(objs, int)
    zs = np.round(np.array(zs, float), 4)
    hint_h = np.array(hint_h, float)

    # if the slicer tagged features, untagged extrusion is start/end G-code (purge lines etc.)
    if np.any(cats != "unknown"):
        keep = cats != "unknown"
        seg, dE, tools, cats, objs, zs, hint_h = (seg[keep], dE[keep], tools[keep], cats[keep],
                                                  objs[keep], zs[keep], hint_h[keep])

    filament_d = _first_float(settings, ["filament_diameter", "material_diameter"], 1.75)
    nozzle = _first_float(settings, ["nozzle_diameter", "machine_nozzle_size"], 0.4)

    # group into layers by z
    uz = np.unique(zs)
    layers = []
    prev = 0.0
    model_warn = []
    for zz in uz:
        m = zs == zz
        h = zz - prev
        hh = hint_h[m][hint_h[m] > 0]
        if len(hh):
            h = float(np.median(hh))
        if h <= 0.01 or h > 2 * nozzle:
            h = _first_float(settings, ["layer_height"], 0.2)
        prev = zz
        s = seg[m]
        L = np.hypot(s[:, 2] - s[:, 0], s[:, 3] - s[:, 1])
        A = dE[m] * math.pi * (filament_d / 2) ** 2 / np.maximum(L, 1e-9)
        wd = (A - math.pi * h * h / 4) / h + h
        wd = np.clip(wd, 0.3 * nozzle, 3.0 * nozzle)
        layers.append(Layer(z=float(zz), h=float(h), seg=s, width=wd, tool=tools[m], cat=cats[m], obj=objs[m]))

    gm = GcodeModel(layers=layers, settings=settings, objects=objects, tools_used=sorted(set(tools.tolist())),
                    flavor=flavor, source=name, warnings=model_warn)
    return gm


def _first_float(settings, keys, default):
    for k in keys:
        if k in settings:
            v = str(settings[k]).replace("%", "").split(",")[0].split(";")[0].strip().strip('"')
            try:
                return float(v)
            except ValueError:
                pass
    return default


def _list_setting(settings, keys):
    for k in keys:
        if k in settings:
            v = str(settings[k]).strip()
            parts = re.split(r"[;,]", v)
            return [p.strip().strip('"') for p in parts if p.strip()]
    return []


def print_settings_summary(settings: dict) -> dict:
    """Normalise the most relevant slicer settings across slicer brands."""
    s = settings
    out = {
        "layer_height": _first_float(s, ["layer_height"], None),
        "first_layer_height": _first_float(s, ["initial_layer_print_height", "first_layer_height",
                                               "layer_height_0"], None),
        "nozzle_diameter": _first_float(s, ["nozzle_diameter", "machine_nozzle_size"], None),
        "line_width": _first_float(s, ["line_width", "extrusion_width", "outer_wall_line_width",
                                       "wall_line_width_0"], None),
        "wall_loops": _first_float(s, ["wall_loops", "perimeters", "wall_line_count"], None),
        "infill_density_pct": _first_float(s, ["sparse_infill_density", "fill_density",
                                               "infill_sparse_density"], None),
        "infill_pattern": (s.get("sparse_infill_pattern") or s.get("fill_pattern") or
                           s.get("infill_pattern")),
        "outer_wall_speed": _first_float(s, ["outer_wall_speed", "external_perimeter_speed",
                                             "speed_wall_0"], None),
        "nozzle_temp": _list_setting(s, ["nozzle_temperature", "temperature",
                                         "material_print_temperature"]),
        "fan_max": _list_setting(s, ["fan_max_speed", "max_fan_speed", "cool_fan_speed_max"]),
        "flow_ratio": _list_setting(s, ["filament_flow_ratio", "extrusion_multiplier", "material_flow"]),
        "filament_type": _list_setting(s, ["filament_type", "material_type"]),
        "filament_name": _list_setting(s, ["filament_settings_id", "filament_preset", "material_name"]),
    }
    if out["infill_density_pct"] is not None and out["infill_density_pct"] <= 1.0 and \
            "%" not in str(s.get("sparse_infill_density", s.get("fill_density", ""))):
        out["infill_density_pct"] *= 100
    return out
