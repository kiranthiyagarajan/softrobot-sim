"""
Calibration from test prints. Every calibration writes a *derived material*
"<base>@<tag>" into data/materials_user.toml, which you then name in the
[materials] section of a part config (or the material field of a design TOML).

  tensile   : tensile coupons (XY = along rasters, Z = across layers) -> stress-strain curve,
              UTS, break strain, interlayer factors kz_strength / kz_strain
  bending   : measured load vs. bending angle of a printed robot -> modulus_scale
              (and tendon friction mu for TDCRs)
  failure   : load at which a printed robot failed + observed mode -> scales that mode's capacity
  interface : butt-joint (TPU | PLA/PETG) coupon strengths -> bond strength
"""
from __future__ import annotations

import csv
import math
import re
import tomllib
from pathlib import Path

import numpy as np

from .materials import USER_LIB_FILE, get_material, load_library


# ------------------------------------------------------------------ toml writer
def _toml_val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float, np.floating, np.integer)):
        return repr(float(v)) if isinstance(v, (float, np.floating)) else str(int(v))
    if isinstance(v, (list, tuple, np.ndarray)):
        return "[" + ", ".join(_toml_val(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _read_user():
    if USER_LIB_FILE.exists():
        with open(USER_LIB_FILE, "rb") as f:
            return tomllib.load(f)
    return {}


def _write_user(d):
    lines = ["# Calibrated materials (written by calibrate.py). Safe to edit by hand.", ""]
    for sect in ("material", "interface"):
        for name, vals in d.get(sect, {}).items():
            lines.append(f'[{sect}."{name}"]')
            for k, v in vals.items():
                if v is None:
                    continue
                lines.append(f"{k} = {_toml_val(v)}")
            lines.append("")
    USER_LIB_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_LIB_FILE.write_text("\n".join(lines), encoding="utf-8")


def save_material(name, base, fields: dict, note: str):
    d = _read_user()
    mats = d.setdefault("material", {})
    entry = dict(mats.get(name, {}))
    entry["based_on"] = base
    entry.update(fields)
    hist = entry.get("history", "")
    entry["history"] = (hist + " | " if hist else "") + note
    entry["source"] = "calibrated from test prints"
    mats[name] = entry
    _write_user(d)


def derived_name(base, tag):
    base = base.split("@")[0]
    return f"{base}@{tag}"


# ------------------------------------------------------------------ csv
def read_csv(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        lines = [l for l in f if l.strip() and not l.lstrip().startswith("#")]
    rd = csv.DictReader(lines)
    for r in rd:
        rows.append({k.strip().lower(): v.strip() for k, v in r.items() if k})
    return rows


def _col(rows, *names):
    for n in names:
        if rows and n in rows[0] and rows[0][n] != "":
            return np.array([float(r[n]) for r in rows if r.get(n, "") != ""])
    return None


# ================================================================== tensile
def tensile(data_csv, base, tag, orientation="xy", area=None, gauge=None, verbose=True):
    rows = read_csv(data_csv)
    strain = _col(rows, "strain")
    if strain is None:
        sp = _col(rows, "strain_pct", "strain_%", "elongation_pct")
        strain = sp / 100 if sp is not None else None
    stress = _col(rows, "stress_mpa", "stress")
    if strain is None or stress is None:
        F = _col(rows, "force_n", "force")
        ext = _col(rows, "extension_mm", "extension", "displacement_mm")
        if F is None or ext is None or not area or not gauge:
            raise ValueError("tensile CSV needs columns strain (or strain_pct) + stress_mpa, or force_n + "
                             "extension_mm with --area (mm^2) and --gauge (mm)")
        strain, stress = ext / gauge, F / area
    o = np.argsort(strain)
    strain, stress = strain[o], stress[o]
    i_brk = int(np.argmax(stress)) if orientation == "z" else len(stress) - 1
    e_break = float(strain[-1])
    uts = float(stress.max())
    # smooth monotone curve, downsample to <= 40 points
    keep = strain > 0
    e, s = strain[keep], np.maximum.accumulate(stress[keep])
    if len(e) > 40:
        q = np.unique(np.r_[np.geomspace(e[0], e[-1], 40)])
        s = np.interp(q, e, s); e = q
    mat = get_material(base)
    base_name = base.split("@")[0]
    name = derived_name(base, tag)
    if orientation.lower() in ("xy", "x", "inplane", "flat"):
        fields = {"curve_strain": [round(float(x), 5) for x in e], "curve_stress": [round(float(x), 4) for x in s],
                  "uts": round(uts, 3), "elong_break": round(e_break, 4), "modulus_scale": 1.0}
        if mat.model == "elastoplastic":
            # elastic modulus from the initial slope (first 0.5% strain or first points)
            m = strain <= max(0.005, strain[min(3, len(strain) - 1)])
            if m.sum() >= 2:
                fields["E"] = round(float(np.polyfit(strain[m], stress[m], 1)[0]), 1)
        note = f"tensile XY from {Path(data_csv).name}: UTS {uts:.1f} MPa, break {100*e_break:.0f}%"
    else:
        # Z coupons: interlayer ratios relative to the current in-plane values
        cur = get_material(name) if name in load_library()[0] else mat
        fields = {"kz_strength": round(uts / cur.uts, 4), "kz_strain": round(e_break / cur.elong_break, 4)}
        note = (f"tensile Z from {Path(data_csv).name}: {uts:.1f} MPa / {100*e_break:.0f}% "
                f"-> kz_strength {fields['kz_strength']:.2f}, kz_strain {fields['kz_strain']:.2f}")
    save_material(name, base_name, fields, note)
    if verbose:
        print(f"{name}: {note}")
        print(get_material(name).summary())
    return name


# ================================================================== interface
def interface(data_csv, soft, stiff, tag=None, verbose=True):
    rows = read_csv(data_csv)
    s = _col(rows, "bond_strength_mpa", "stress_mpa", "strength_mpa")
    if s is None:
        F = _col(rows, "force_n"); A = _col(rows, "area_mm2")
        s = F / A
    d = _read_user()
    key = f"{soft}-{stiff}" if tag is None else f"{soft}-{stiff}"
    d.setdefault("interface", {})[key] = {"bond_strength": round(float(np.mean(s)), 3), "Kt": 1.5,
                                          "source": f"calibrated: mean of {len(s)} butt-joint tests "
                                                    f"(sd {np.std(s):.2f} MPa) from {Path(data_csv).name}"}
    _write_user(d)
    if verbose:
        print(f"interface {key}: bond strength {np.mean(s):.2f} +/- {np.std(s):.2f} MPa (n={len(s)})")
    return key


# ================================================================== bending / pressure fit
def _load_series(data_csv):
    rows = read_csv(data_csv)
    load = _col(rows, "tendon_force_n", "force_n", "pressure_kpa", "load")
    ang = _col(rows, "angle_deg", "tip_angle_deg", "angle")
    if load is None or ang is None:
        raise ValueError("bending CSV needs columns (tendon_force_n | pressure_kpa | load) and angle_deg")
    if rows and "direction" in rows[0]:
        m = np.array([r.get("direction", "load").lower() != "unload" for r in rows])
        load, ang = load[m], ang[m]
    o = np.argsort(load)
    return load[o], np.abs(ang[o])


def _sim_angles(model_kind, model, study, loads):
    from .analysis import run_sweep
    vals = np.r_[0.0, loads]
    if model_kind == "parametric_tdcr":
        sw = run_sweep(model.rod, model.load_case, vals, model.ctx, "load", "")
    else:
        sign = 1.0 if model.type == "tdcr" else -1.0
        sw = run_sweep(model.rod, study.load_case, vals, model.ctx, "load", "", angle_sign=sign)
    a = np.full(len(loads), np.nan)
    a[: max(0, len(sw.steps) - 1)] = sw.angles[1:]
    return a


def fit_bending(input_path, data_csv, tag, config=None, fit_friction=False, verbose=True):
    """Fit the soft material's modulus_scale (and tendon friction) to a measured load-angle curve."""
    from scipy.optimize import least_squares
    from .loader import build
    loads, meas = _load_series(data_csv)
    kind, model, study, cfg = build(input_path, config, verbose=False)
    mat = model.soft if hasattr(model, "soft") else model.mat
    base_scale = mat.modulus_scale
    is_tdcr = (kind == "parametric_tdcr") or model.type == "tdcr"

    def set_params(p):
        mat.modulus_scale = base_scale * math.exp(p[0])
        mat._lut = None
        if fit_friction and is_tdcr:
            mu = max(0.0, p[1])
            if kind == "parametric_tdcr":
                model.mu = mu
            else:
                study.mu = mu

    def resid(p):
        set_params(p)
        a = _sim_angles(kind, model, study, loads)
        r = a - meas
        return np.where(np.isfinite(r), r, 200.0)

    p0 = [0.0] + ([float(model.mu if kind == "parametric_tdcr" else study.mu)] if fit_friction and is_tdcr else [])
    r0 = resid(p0)
    lb = [-3.0] + ([0.0] if len(p0) > 1 else [])
    ub = [3.0] + ([1.0] if len(p0) > 1 else [])
    sol = least_squares(resid, p0, bounds=(lb, ub), diff_step=0.02, max_nfev=60)
    r1 = resid(sol.x)
    scale = base_scale * math.exp(sol.x[0])
    rms0, rms1 = float(np.sqrt(np.mean(r0 ** 2))), float(np.sqrt(np.mean(r1 ** 2)))
    name = derived_name(mat.name, tag)
    note = (f"bending fit on {Path(input_path).name} with {Path(data_csv).name}: modulus_scale {scale:.3f}, "
            f"RMS error {rms0:.1f} -> {rms1:.1f} deg")
    save_material(name, mat.name.split("@")[0], {"modulus_scale": round(scale, 4)}, note)
    out = {"material": name, "modulus_scale": scale, "rms_before": rms0, "rms_after": rms1,
           "loads": loads, "measured": meas, "pred_before": r0 + meas, "pred_after": r1 + meas}
    if len(sol.x) > 1:
        out["friction_mu"] = float(sol.x[1])
        note += f", friction mu {sol.x[1]:.3f} (set [tendons] friction_mu)"
    if verbose:
        print(note)
        print(f"-> use material '{name}' in your config" +
              (f" and friction_mu = {out['friction_mu']:.3f}" if "friction_mu" in out else ""))
    return out


# ================================================================== failure observations
MODE_CAPACITY = {
    "layer_separation": ("kz_strength", "kz_strain"),
    "wall_layer_separation": ("kz_strength", "kz_strain"),
    "corner_layer_separation": ("kz_strength", "kz_strain"),
    "tearing": ("tear_energy",),
    "rupture": ("elong_break", "uts"),
    "wall_rupture": ("elong_break", "uts"),
}


def fit_failure(input_path, failure_load, mode, tag, config=None, verbose=True):
    """Scale a failure-mode capacity so that utilisation = 1 at the observed failure load."""
    from .loader import build
    from .analysis import run_sweep
    kind, model, study, cfg = build(input_path, config, verbose=False)
    vals = np.linspace(0, failure_load, 9)
    if kind == "parametric_tdcr":
        sw = model.sweep(F_max=failure_load, steps=8)
    else:
        sw = study.sweep(max_load=failure_load, steps=8)
    mu = sw.steps[-1].assess.max_util()
    if sw.loads[-1] < failure_load - 1e-9:
        raise RuntimeError("model did not reach the failure load (no equilibrium) - calibrate stiffness first")
    if mode == "debond":
        u = mu.get("debond", (0, 0, ""))[0]
        if u <= 0:
            raise ValueError("model has no multi-material interface")
        d = _read_user()
        lib = load_library()[1]
        # find interface key
        mats = [m for m in (model.tool_mat.values() if hasattr(model, "tool_mat") else [model.mat, model.disk_mat])]
        from .materials import get_interface
        info = get_interface(mats[0], mats[1])
        new = info["bond_strength"] * u
        d.setdefault("interface", {})[info["key"]] = {"bond_strength": round(new, 3), "Kt": info.get("Kt", 1.5),
                                                      "source": f"back-calculated from failure of {Path(input_path).name} "
                                                                f"at {failure_load:g}"}
        _write_user(d)
        if verbose:
            print(f"{info['key']} bond strength {info['bond_strength']:.2f} -> {new:.2f} MPa")
        return info["key"]
    if mode not in MODE_CAPACITY:
        raise ValueError(f"mode must be one of {list(MODE_CAPACITY) + ['debond']}")
    u = mu.get(mode, (0, 0, ""))[0]
    if u <= 1e-6:
        raise ValueError(f"mode '{mode}' is not loaded in this model at that load")
    # which material failed: named in the location detail ("... surface of PLA")
    detail = mu.get(mode, (0, 0, ""))[2]
    cands = list(model.tool_mat.values()) if hasattr(model, "tool_mat") else         [m for m in (model.mat, getattr(model, "disk_mat", None)) if m is not None]
    mat = model.soft if hasattr(model, "soft") else model.mat
    for m in sorted(cands, key=lambda m: -len(m.name)):
        if m.name in detail:
            mat = m
            break
    fields = {}
    for f in MODE_CAPACITY[mode]:
        fields[f] = round(getattr(mat, f) * u, 5)
    name = derived_name(mat.name, tag)
    note = (f"failure ({mode}) of {Path(input_path).name} at {failure_load:g}: predicted utilisation was {u:.2f}; "
            + ", ".join(f"{k} {getattr(mat, k):.3g}->{v:.3g}" for k, v in fields.items()))
    save_material(name, mat.name.split("@")[0], fields, note)
    if verbose:
        print(note)
        print(f"-> use material '{name}' in your config")
    return name


# ================================================================== creep (hold test) and fatigue
def _held_solver(kind, model, study, load):
    if kind == "tdcr3d":
        act = model.actuation(load)
        return model.rod, (lambda: model.solve(act))
    if kind == "parametric_tdcr":
        return model.rod, (lambda: model.rod.solve(model.load_case(load)))
    return model.rod, (lambda: model.rod.solve(study.load_case(load)))


def fit_creep(input_path, data_csv, load, tag, config=None, verbose=True):
    """Fit creep_C of the soft material to a hold test: constant load, tip angle vs time.
    CSV columns: time_s, angle_deg (the first row should be the reading ~10 s after loading)."""
    from .loader import build
    from .creep import fit_creep_C
    rows = read_csv(data_csv)
    t = _col(rows, "time_s", "time", "t_s")
    ang = _col(rows, "angle_deg", "tip_angle_deg", "angle")
    if t is None or ang is None or len(t) < 3:
        raise ValueError("creep CSV needs columns time_s, angle_deg and at least 3 rows")
    o = np.argsort(t)
    t, ang = t[o], np.abs(ang[o])
    kind, model, study, cfg = build(input_path, config, verbose=False)
    mat = model.planar.mat if kind == "tdcr3d" else (model.soft if hasattr(model, "soft") else model.mat)
    rod, solve = _held_solver(kind, model, study, load)
    C, rms = fit_creep_C(rod, solve, list(t), list(ang), base_material=mat.name)
    name = derived_name(mat.name, tag)
    note = (f"creep hold test on {Path(input_path).name} at {load:g} ({Path(data_csv).name}, "
            f"{t[0]:g}-{t[-1]:g} s): creep_C {C:.4f} per decade, drift RMS {100 * rms:.1f} %")
    save_material(name, mat.name.split("@")[0], {"creep_C": round(C, 5), "creep_t_ref": float(t[0])}, note)
    if verbose:
        print(note)
        print(f"-> use material '{name}' in your config")
    return {"material": name, "creep_C": C, "rms": rms}


def fit_fatigue(input_path, load, cycles, tag, config=None, verbose=True):
    """A printed robot cycled 0 -> load failed after `cycles`: scale the fatigue coefficient of the
    material at the predicted weakest location so that the predicted life matches."""
    from .loader import build
    from .fatigue import assessment_life
    kind, model, study, cfg = build(input_path, config, verbose=False)
    if kind == "tdcr3d":
        sw = model.sweep_result(F_max=load, steps=8)
    else:
        sw = model.sweep(F_max=load, steps=8) if kind == "parametric_tdcr" else study.sweep(max_load=load, steps=8)
    if sw.loads[-1] < load - 1e-9:
        raise RuntimeError("model did not reach the load (no equilibrium) - calibrate stiffness first")
    N_pred, s, where = assessment_life(sw.steps[-1].assess)
    if N_pred <= 0:
        raise ValueError("the model predicts static failure at this load - calibrate strength with "
                         "`calibrate.py failure` first")
    if N_pred >= 1e11:
        raise ValueError("the model predicts no fatigue damage at this load (below the crack-growth threshold); "
                         "lower fatigue_threshold of the material by hand")
    pm = model.planar if kind == "tdcr3d" else model
    cands = list(pm.tool_mat.values()) if hasattr(pm, "tool_mat") else \
        [m for m in (pm.mat, getattr(pm, "disk_mat", None)) if m is not None]
    mat = next((m for m in sorted(cands, key=lambda m: -len(m.name)) if m.name in where), None)
    if mat is None or "interface" in where or where.startswith("anchor"):
        raise ValueError(f"weakest location is '{where}': only material fatigue (crack growth in TPU, "
                         "stress-life of PLA/PETG) can be calibrated from cycles")
    ratio = N_pred / float(cycles)
    if "crack growth" in where:
        fields = {"fatigue_B": round(mat.fatigue_B * ratio, 6)}          # N ~ 1/B
    else:
        fields = {"fatigue_sf": round(mat.fatigue_sf * (float(cycles) / N_pred) ** (-mat.basquin_b), 5)}
    name = derived_name(mat.name, tag)
    note = (f"fatigue of {Path(input_path).name}: failed after {cycles:g} cycles at {load:g}, model predicted "
            f"{N_pred:.3g} ({where}); " + ", ".join(f"{k} {getattr(mat, k):.3g}->{v:.3g}" for k, v in fields.items()))
    save_material(name, mat.name.split("@")[0], fields, note)
    if verbose:
        print(note)
        print(f"-> use material '{name}' in your config")
    return {"material": name, **fields, "predicted": N_pred, "where": where}
