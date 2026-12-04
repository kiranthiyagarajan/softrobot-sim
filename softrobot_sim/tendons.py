"""
Tendons: one definition shared by design files, sliced parts, the tendon editor in the app and the
command line. Each tendon is a [[tendon]] table in the part's settings file (sliced files and meshes)
or in the design file:

    [[tendon]]
    name = "A"                 # label (optional, default T1, T2, ...)
    hole = 1                   # sliced part / mesh: follow detected hole no. 1 along the robot
    # ... or a fixed position in the cross-section, measured from the robot's centre line:
    angle_deg = 0.0            # part: angle in its slice plane from the first axis (e.g. X toward Y);
                               # design: 0 = +y of the section, 90 = +z
    radius = 6.0               # mm from the centre line
    anchor = 60.0              # mm from the clamped base where the tendon is tied off; "tip" = free end
                               # (default: the tip, or where its hole ends)
    max_force = 20.0           # N, the largest pull in a load sweep
    # optional, per tendon (defaults come from [tendons]):
    friction_mu = 0.1          # capstan friction along its path
    pretension = 0.0           # N, always applied (antagonistic co-contraction)
    knot_diameter = 2.0        # mm, knot / crimp at the anchor
    anchor_thickness = 2.0     # mm of material the knot bears on

Tendons tied off at the same place form a segment: a robot whose tendons end at 60 mm and at the
tip is a two-segment robot. Pulling a segment toward a direction shares the force between its
tendons (the smallest non-negative set of forces with the requested bending moment).

Without any [[tendon]] table a sliced part keeps the planar model (its tendon hole is found
automatically) and design files keep [tendons] offset / [[segments]].
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from . import tomlw

KEYS = {"name", "hole", "angle_deg", "radius", "anchor", "max_force", "friction_mu", "pretension",
        "knot_diameter", "anchor_thickness", "segment"}
NUM = {"angle_deg", "radius", "max_force", "friction_mu", "pretension", "knot_diameter", "anchor_thickness"}
ANCHOR_MERGE = 0.5          # mm: anchors closer than this are the same segment


@dataclass
class TendonDef:
    name: str
    u: float                  # position in the editor frame (from the centre line), mm
    v: float
    anchor: float             # arc length of the anchor from the clamped base, mm
    max_force: float
    mu: float
    pretension: float
    knot: float
    t_anchor: float
    hole: int | None = None   # 1-based detected hole (parts)
    anchor_tip: bool = True
    y: float = 0.0            # position in the rod's section frame (set by the model)
    z: float = 0.0
    path: np.ndarray | None = field(default=None, repr=False)   # (n_elements, 2) y, z per element

    @property
    def angle(self):
        return math.degrees(math.atan2(self.v, self.u)) % 360.0

    @property
    def radius(self):
        return math.hypot(self.u, self.v)

    def public(self):
        return {"name": self.name, "hole": self.hole, "angle_deg": round(self.angle, 3),
                "radius": round(self.radius, 4), "u": round(self.u, 4), "v": round(self.v, 4),
                "anchor": round(self.anchor, 3), "anchor_tip": self.anchor_tip,
                "max_force": self.max_force, "friction_mu": self.mu, "pretension": self.pretension,
                "knot_diameter": self.knot, "anchor_thickness": self.t_anchor}


def defaults_from(td: dict, max_force: float, hole_d: float = 1.2) -> dict:
    """Per-tendon defaults from a [tendons] table."""
    return {"max_force": float(max_force), "friction_mu": float(td.get("friction_mu", 0.0)),
            "pretension": float(td.get("pretension", td.get("antagonist_pretension", 0.0))),
            "knot_diameter": float(td.get("knot_diameter", 2.0 * hole_d)),
            "anchor_thickness": float(td.get("tip_anchor_thickness", 2.0))}


def _num(where, k, v, lo=None, strict=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{where}: {k} must be a number (got {v!r})")
    v = float(v)
    if lo is not None and (v <= lo if strict else v < lo):
        raise ValueError(f"{where}: {k} must be {'>' if strict else '>='} {lo:g} (got {v:g})")
    return v


def parse(entries, length: float, defaults: dict, holes: list | None = None,
          segment_ends: list | None = None) -> tuple[list[TendonDef], list[str]]:
    """[[tendon]] tables -> TendonDef list (positions in the editor frame), warnings.

    holes: detected holes of a sliced part, [{"u", "v", "s0", "s1"}, ...] (1-based in the file);
    None for design files, where a tendon needs angle_deg and radius.
    segment_ends: arc lengths of the [[segments]] ends of a design (for `segment = k`)."""
    if not isinstance(entries, list):
        raise ValueError("[[tendon]] must be a list of tables (write each tendon as its own [[tendon]] block)")
    out, warn, names = [], [], set()
    for i, e in enumerate(entries):
        where = f"[[tendon]] no. {i + 1}"
        if not isinstance(e, dict):
            raise ValueError(f"{where} is not a table")
        bad = sorted(set(e) - KEYS)
        if bad:
            raise ValueError(f"{where}: unknown key(s) {', '.join(bad)} (known: {', '.join(sorted(KEYS))})")
        name = str(e.get("name") or f"T{i + 1}")
        if name in names:
            raise ValueError(f"{where}: name '{name}' is used twice")
        names.add(name)
        where = f"tendon '{name}'"
        hole = e.get("hole")
        if hole is not None:
            if holes is None:
                raise ValueError(f"{where}: 'hole' only applies to sliced files and meshes; give angle_deg and radius")
            if isinstance(hole, bool) or not isinstance(hole, int) or not 1 <= hole <= len(holes):
                raise ValueError(f"{where}: hole must be 1 .. {len(holes)} (the detected holes)" if holes else
                                 f"{where}: no tendon holes were detected in this part; give angle_deg and radius")
            if "angle_deg" in e or "radius" in e:
                raise ValueError(f"{where}: give either hole or angle_deg + radius, not both")
            hd = holes[hole - 1]
            u, v = float(hd["u"]), float(hd["v"])
        else:
            if "angle_deg" not in e or "radius" not in e:
                raise ValueError(f"{where}: needs a position: angle_deg and radius" + (" (or hole = n)" if holes is not None else ""))
            a = _num(where, "angle_deg", e["angle_deg"])
            r = _num(where, "radius", e["radius"], 0.0)
            u, v = r * math.cos(math.radians(a)), r * math.sin(math.radians(a))
        # anchor
        tip = True
        if "segment" in e:
            if segment_ends is None:
                raise ValueError(f"{where}: 'segment' needs [[segments]] in the design; use anchor = <mm>")
            sg = e["segment"]
            if isinstance(sg, bool) or not isinstance(sg, int) or not 1 <= sg <= len(segment_ends):
                raise ValueError(f"{where}: segment must be 1 .. {len(segment_ends)}")
            if "anchor" in e:
                raise ValueError(f"{where}: give either segment or anchor, not both")
            anchor = float(segment_ends[sg - 1])
            tip = sg == len(segment_ends)
        elif isinstance(e.get("anchor"), str):
            if e["anchor"].strip().lower() != "tip":
                raise ValueError(f"{where}: anchor must be a distance in mm or \"tip\" (got {e['anchor']!r})")
            anchor = length                                       # explicit: the tip, even if a hole ends earlier
        elif "anchor" in e:
            anchor = _num(where, "anchor", e["anchor"], 0.0, strict=True)
            if anchor > length + 1e-6:
                raise ValueError(f"{where}: anchor {anchor:g} mm is beyond the robot ({length:.1f} mm long)")
            tip = anchor >= length - ANCHOR_MERGE
            anchor = length if tip else anchor
        elif hole is not None and float(holes[hole - 1]["s1"]) < length - 1.0:
            anchor, tip = float(holes[hole - 1]["s1"]), False     # tied off where its hole ends
        else:
            anchor = length
        vals = {}
        for k, lo, strict in (("max_force", 0.0, True), ("friction_mu", 0.0, False), ("pretension", 0.0, False),
                              ("knot_diameter", 0.0, True), ("anchor_thickness", 0.0, True)):
            vals[k] = _num(where, k, e[k], lo, strict) if k in e else float(defaults[k])
        t = TendonDef(name, u, v, anchor, vals["max_force"], vals["friction_mu"], vals["pretension"],
                      vals["knot_diameter"], vals["anchor_thickness"], hole=hole, anchor_tip=tip)
        if hole is not None and anchor > float(holes[hole - 1]["s1"]) + 1.0:
            warn.append(f"{where}: anchored at {anchor:.1f} mm but hole {hole} ends at "
                        f"{float(holes[hole - 1]['s1']):.1f} mm (it would run outside the part)")
        if t.radius < 0.3 and hole is None:
            warn.append(f"{where}: on the centre line, so it cannot bend the robot")
        out.append(t)
    return out, warn


def segments(tendons: list[TendonDef], length: float) -> list[dict]:
    """Group tendons by anchor: [{index, s0, s_end, length, tendon_ids, n, radius, angles, max_force}]."""
    ends = []
    for t in sorted(tendons, key=lambda t: t.anchor):
        if not ends or t.anchor - ends[-1] > ANCHOR_MERGE:
            ends.append(t.anchor)
    out, s0 = [], 0.0
    for j, se in enumerate(ends):
        ids = [i for i, t in enumerate(tendons) if abs(t.anchor - se) <= ANCHOR_MERGE]
        for i in ids:
            tendons[i].anchor = se
        out.append(dict(index=j, s0=s0, s_end=se, length=round(se - s0, 6), tendon_ids=ids, n=len(ids),
                        radius=max(tendons[i].radius for i in ids),
                        angles=[tendons[i].angle for i in ids],
                        max_force=max(tendons[i].max_force for i in ids)))
        s0 = se
    return out


def check_segments(segs: list[dict], tendons: list[TendonDef]) -> list[str]:
    warn = []
    for sg in segs:
        n = sg["n"]
        if n == 2:
            a = [tendons[i].angle for i in sg["tendon_ids"]]
            d = abs((a[0] - a[1] + 180) % 360 - 180)
            if d < 150:
                warn.append(f"Segment {sg['index'] + 1}: its two tendons are {d:.0f} deg apart, so it can only "
                            "bend within that angle. Use an opposite pair (planar) or 3+ tendons for 3-D.")
    return warn


# ---------------------------------------------------------------------- writing
def to_entries(items: list[dict], defaults: dict) -> list[dict]:
    """Tendons from the editor -> [[tendon]] dicts (defaults left out so the file stays short)."""
    out = []
    for i, t in enumerate(items):
        e = {"name": str(t.get("name") or f"T{i + 1}")}
        if t.get("hole"):
            e["hole"] = int(t["hole"])
        else:
            e["angle_deg"] = round(float(t["angle_deg"]), 2)
            e["radius"] = round(float(t["radius"]), 3)
        anc = t.get("anchor", "tip")
        if t.get("anchor_tip") or anc in (None, "", "tip"):
            if not t.get("hole"):
                pass                                   # the tip is the default
            else:
                e["anchor"] = "tip"
        else:
            e["anchor"] = round(float(anc), 2)
        for k in ("max_force", "friction_mu", "pretension", "knot_diameter", "anchor_thickness"):
            if t.get(k) is not None and t.get(k) != "":
                v = float(t[k])
                if k not in defaults or abs(v - float(defaults[k])) > 1e-9:
                    e[k] = v
        out.append(e)
    return out


def blocks(entries: list[dict]) -> str:
    lines = ["# Tendons (edit here or in the app: Simulation > Tendons...). One [[tendon]] per tendon;",
             "# keys: name, hole | angle_deg + radius, anchor (mm from the base or \"tip\"), max_force,",
             "# friction_mu, pretension, knot_diameter, anchor_thickness.", ""]
    for e in entries:
        lines.append("[[tendon]]")
        lines += [f"{tomlw.key(k)} = {tomlw.value(v)}" for k, v in e.items()]
        lines.append("")
    return "\n".join(lines)


_HDR = re.compile(r"^\s*\[(\[)?\s*([^\]\[]+?)\s*\](\])?\s*(#.*)?$")


def replace_blocks(text: str, new: str, drop=("tendon",)) -> str:
    """Remove every [[name]] / [name.*] table for name in drop (with the comment header this module
    writes) and append `new`. Everything else, comments included, is kept."""
    lines = text.replace("\r\n", "\n").split("\n")
    keep, buf, dropping = [], [], False

    def dropped(name):
        return any(name == d or name.startswith(d + ".") for d in drop)

    for ln in lines:
        m = _HDR.match(ln)
        if m:
            if dropping:
                # comments right before the next header belong to it
                tail = []
                while buf and buf[-1].lstrip().startswith("#"):
                    tail.insert(0, buf.pop())
                keep += tail
                buf = []
            dropping = dropped(m.group(2).strip())
            if dropping:
                continue
        if dropping:
            buf.append(ln)
        else:
            keep.append(ln)
    out = "\n".join(keep)
    out = re.sub(r"\n# Tendons \(edit here or in the app[^\n]*\n#[^\n]*\n#[^\n]*\n", "\n", out)
    out = out.rstrip("\n") + "\n"
    return out + ("\n" + new.rstrip("\n") + "\n" if new.strip() else "")
