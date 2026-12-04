"""
Material models for 3D-printed soft robots.

Units everywhere in this package: mm, N, MPa (= N/mm^2), kg/m^3 for density.

Two constitutive families:

* "hyperelastic" (TPU grades): defined by a uniaxial *tension* curve
  (nominal stress vs engineering strain), either a 3-parameter default curve
      P(e) = (E0 - E_inf) * e_s * tanh(e / e_s) + E_inf * e
  (initial modulus E0, strain-softening around e_s, linear stiffening E_inf)
  or a measured table from your own tensile test. The tension curve is turned
  into a full 3D incompressible model with the Marlow construction
  (W depends on I1 only, W'(I1) read directly off the uniaxial curve).
  That gives physically consistent compression and plane-strain/biaxial
  behaviour (needed for pneumatic membranes) from a single tensile test.

* "elastoplastic" (PLA, PETG, other rigid filaments): bilinear elastic /
  hardening curve, symmetric in tension/compression.

Printed-part anisotropy is handled with strength factors:
  kz_strength = interlayer (Z) strength / in-plane strength
  kz_strain   = interlayer break strain / in-plane break strain
  kz_tear     = interlayer tearing energy / in-plane tearing energy
  layer_Kt    = micro-notch factor of the layer "valleys" on side walls
and a modulus_scale that absorbs print quality (under-extrusion, voids).
All of these are meant to be overwritten by calibration from test prints.
"""
from __future__ import annotations

import copy
import math
import tomllib
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator

PKG_DIR = Path(__file__).resolve().parent
from . import paths as _paths
DATA_DIR = _paths.DATA
LIB_FILE = _paths.LIB_FILE
USER_LIB_FILE = _paths.USER_LIB_FILE          # calibrated materials (writable workspace)

G_ACCEL = 9.81  # m/s^2


def stretch_from_I1(I1):
    """Tension-branch stretch (lambda >= 1) of uniaxial incompressible state with first invariant I1."""
    I1 = np.maximum(np.asarray(I1, dtype=float), 3.0 + 1e-14)
    r = 2.0 * np.sqrt(I1 / 3.0)
    arg = np.clip(-(3.0 / I1) * np.sqrt(3.0 / I1), -1.0, 1.0)
    return r * np.cos(np.arccos(arg) / 3.0)


@dataclass
class Material:
    name: str
    family: str = "TPU"              # TPU, PLA, PETG, ...
    model: str = "hyperelastic"      # hyperelastic | elastoplastic
    density: float = 1210.0          # kg/m^3
    # default hyperelastic tension curve
    E0: float = 26.0
    E_inf: float = 6.0
    eps_soft: float = 0.12
    # elastoplastic curve
    E: float = 3000.0
    yield_stress: float = 50.0
    hardening: float = 0.0
    # optional measured tension curve (overrides the parametric one)
    curve_strain: list | None = None
    curve_stress: list | None = None
    # strength / failure
    uts: float = 35.0                # MPa, in-plane (along rasters)
    elong_break: float = 5.5         # engineering strain at break, in-plane
    kz_strength: float = 0.75
    kz_strain: float = 0.5
    tear_energy: float = 80.0        # N/mm (= kJ/m^2), critical tearing energy, in-plane
    kz_tear: float = 0.5
    layer_Kt: float = 1.3
    # time-dependent behaviour (placeholders until calibrated, see docs/TEST_PROCEDURE.md)
    creep_C: float = 0.06            # creep strain growth per decade of hold time (log-time creep law)
    creep_tau: float = 1.0           # s, onset time of the log-time creep law
    creep_t_ref: float = 10.0        # s, hold time at which the quasi-static curve applies (test reading)
    fatigue_B: float = 0.3           # mm/cycle crack growth at T = T_c (Lake-Thomas: dc/dN = B (T/T_c)^beta)
    fatigue_beta: float = 3.0        # crack-growth exponent
    fatigue_threshold: float = 0.002  # T0 / T_c: no crack growth below this tearing-energy ratio
    basquin_b: float = -0.10         # stress-life exponent (rigid plastics, bonds, anchors)
    fatigue_sf: float = 1.0          # fatigue strength coefficient / static strength
    modulus_scale: float = 1.0
    shore: str = ""
    source: str = "library default (typical datasheet range) - calibrate with your prints"
    notes: str = ""
    pack: str = ""                   # material pack it came from ("" = built-in library / your calibrations)

    # ------------------------------------------------------------------ setup
    def __post_init__(self):
        self._lut = None

    def copy(self, **changes) -> "Material":
        m = copy.deepcopy(self)
        for k, v in changes.items():
            setattr(m, k, v)
        m._lut = None
        return m

    def to_dict(self):
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None and not k.startswith("_")}

    @property
    def is_hyperelastic(self):
        return self.model == "hyperelastic"

    # --------------------------------------------------------- raw tension curve
    def _tension_raw(self, e):
        """Nominal stress for e >= 0 before modulus_scale."""
        e = np.asarray(e, dtype=float)
        if self.curve_strain is not None and self.curve_stress is not None:
            xs = np.asarray(self.curve_strain, float)
            ys = np.asarray(self.curve_stress, float)
            if xs[0] > 0:
                xs = np.r_[0.0, xs]
                ys = np.r_[0.0, ys]
            f = PchipInterpolator(xs, ys, extrapolate=False)
            out = f(np.clip(e, 0, xs[-1]))
            slope_end = (ys[-1] - ys[-2]) / max(xs[-1] - xs[-2], 1e-12)
            slope_end = max(slope_end, 1e-3 * (ys[1] - ys[0]) / max(xs[1] - xs[0], 1e-12))
            out = np.where(e > xs[-1], ys[-1] + slope_end * (e - xs[-1]), out)
            return out
        if self.is_hyperelastic:
            es = self.eps_soft
            return (self.E0 - self.E_inf) * es * np.tanh(e / es) + self.E_inf * e
        ey = self.yield_stress / self.E
        return np.where(e <= ey, self.E * e, self.yield_stress + self.hardening * (e - ey))

    def initial_modulus(self):
        h = 1e-6
        return float(self._tension_raw(np.array([h]))[0] / h) * self.modulus_scale

    # --------------------------------------------------------------- lookup table
    def _build_lut(self):
        emax = max(4.0 * self.elong_break, 3.0)
        g = np.unique(np.concatenate([
            np.linspace(-0.85, -0.05, 500),
            np.linspace(-0.05, 0.05, 1001),
            np.linspace(0.05, 1.0, 1200),
            np.linspace(1.0, emax, 1500),
        ]))
        sig = np.empty_like(g)
        pos = g >= 0
        sig[pos] = self._tension_raw(g[pos])
        neg = ~pos
        if self.is_hyperelastic:
            lam = 1.0 + g[neg]
            I1 = lam ** 2 + 2.0 / lam
            lt = stretch_from_I1(I1)
            Pt = self._tension_raw(lt - 1.0)
            E0 = self._tension_raw(np.array([1e-7]))[0] / 1e-7
            den = 2.0 * (lt - lt ** -2)
            W1 = np.where(lt - 1.0 > 1e-6, Pt / np.maximum(den, 1e-30), E0 / 6.0)
            sig[neg] = 2.0 * (lam - lam ** -2) * W1
        else:
            sig[neg] = -self._tension_raw(-g[neg])
        sig *= self.modulus_scale
        tan = np.gradient(sig, g)
        # strain energy density W(e) = int P de  (from 0)
        W = np.concatenate([[0.0], np.cumsum(0.5 * (sig[1:] + sig[:-1]) * np.diff(g))])
        i0 = np.searchsorted(g, 0.0)
        W = W - np.interp(0.0, g, W)
        # Neuber helper on tension branch: q(e) = sigma(e) * e, monotone for e >= 0
        gp = g[i0:]
        q = np.maximum.accumulate(sig[i0:] * gp)
        dg = np.diff(g)
        self._lut = dict(g=g, sig=sig, tan=tan, W=W, gp=gp, q=q, g_in=g[1:-1].copy(),
                         ds=np.diff(sig) / dg, dt=np.diff(tan) / dg)     # slopes per interval

    @property
    def lut(self):
        if self._lut is None:
            self._build_lut()
        return self._lut

    # --------------------------------------------------------------- public API
    def stress_tangent(self, eps):
        """Uniaxial nominal stress [MPa] and tangent modulus for engineering strain eps."""
        L = self.lut
        g, s, t = L["g"], L["sig"], L["tan"]
        eps = np.asarray(eps, dtype=float)
        # linear interpolation in the table, as np.interp but with one search for both columns
        # (this is the innermost call of every section solve)
        j = L["g_in"].searchsorted(eps, side="right")          # interval index, clamped to the table
        d = eps - g[j]
        sig = s[j] + L["ds"][j] * d
        tan = t[j] + L["dt"][j] * d
        hi = eps > g[-1]
        lo = eps < g[0]
        if hi.any():
            sig = np.where(hi, s[-1] + t[-1] * (eps - g[-1]), sig)
            tan = np.where(hi, t[-1], tan)
        if lo.any():
            sig = np.where(lo, s[0] + t[0] * (eps - g[0]), sig)
            tan = np.where(lo, t[0], tan)
        return sig, tan

    def stress(self, eps):
        return self.stress_tangent(eps)[0]

    def energy(self, eps):
        L = self.lut
        return np.interp(eps, L["g"], L["W"])

    def neuber_local(self, sig_n, eps_n, Kt):
        """Neuber's rule: sigma_l * eps_l = Kt^2 * sigma_n * eps_n (tension only)."""
        L = self.lut
        target = (np.asarray(Kt) ** 2) * np.maximum(sig_n, 0) * np.maximum(eps_n, 0)
        eps_l = np.interp(target, L["q"], L["gp"])
        over = target > L["q"][-1]
        if np.any(over):
            # beyond table: extrapolate assuming tangent at end
            eps_l = np.where(over, L["gp"][-1] * np.sqrt(target / L["q"][-1]), eps_l)
        sig_l = self.stress(eps_l)
        return sig_l, eps_l

    def W1(self, I1):
        """Marlow dW/dI1 (hyperelastic only)."""
        lt = stretch_from_I1(I1)
        Pt = self.stress(lt - 1.0)
        den = 2.0 * (lt - lt ** -2)
        E0 = self.initial_modulus()
        return np.where(lt - 1.0 > 1e-6, Pt / np.maximum(den, 1e-30), E0 / 6.0)

    def plane_strain_stress(self, lam):
        """Nominal membrane stress for plane-strain stretch lam (wall clamped along its length)."""
        lam = np.asarray(lam, float)
        if self.is_hyperelastic:
            I1 = lam ** 2 + 1.0 + lam ** -2
            return 2.0 * (lam - lam ** -3) * self.W1(I1)
        nu = 0.35
        return self.stress(lam - 1.0) / (1 - nu ** 2)

    # strengths -------------------------------------------------------------
    @property
    def strength_z(self):
        return self.kz_strength * self.uts

    @property
    def break_strain_z(self):
        return self.kz_strain * self.elong_break

    def summary(self):
        if self.is_hyperelastic:
            kind = (f"hyperelastic, E0={self.initial_modulus():.1f} MPa, "
                    f"stress@100%={self.stress(1.0):.2f} MPa")
        else:
            kind = f"elastoplastic, E={self.E*self.modulus_scale:.0f} MPa, yield={self.yield_stress:.0f} MPa"
        curve = "measured curve" if self.curve_strain else "default curve"
        return (f"{self.name:<22s} {kind}; UTS={self.uts:.1f} MPa, break={self.elong_break*100:.0f}%, "
                f"Z-strength={self.strength_z:.1f} MPa, Z-break={self.break_strain_z*100:.0f}%  [{curve}]")


# ============================================================================ library
def _load_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)


_FIELDS = set(Material.__dataclass_fields__.keys())


def _mat_from_dict(name, d):
    d = {k: v for k, v in d.items() if k in _FIELDS and k != "name"}
    return Material(name=name, **d)


def load_library(include_user=True):
    """Return (materials dict, interfaces dict, shore table): the built-in library, then the installed
    material packs (packs.py), then your calibrations (data/materials_user.toml); later layers win."""
    base = _load_toml(LIB_FILE)
    mats = {}
    for name, d in base.get("material", {}).items():
        mats[name] = _mat_from_dict(name, d)
    inter = dict(base.get("interface", {}))
    shore = base.get("tpu_shore_table", {})
    if include_user:
        from .packs import pack_layers, merge_layer
        for pack_name, data in pack_layers():
            merge_layer(mats, inter, data, pack_name)
        merge_layer(mats, inter, _load_toml(USER_LIB_FILE))
    return mats, inter, shore


def tpu_from_shore(shore_A: float, shore_table: dict | None = None) -> Material:
    """Interpolate a TPU of arbitrary Shore A hardness from the library table."""
    if shore_table is None:
        _, _, shore_table = load_library(include_user=False)
    tab = shore_table
    S = np.asarray(tab["shore_A"], float)
    def ip(key):
        return float(np.interp(shore_A, S, np.asarray(tab[key], float)))
    return Material(
        name=f"TPU_{shore_A:g}A", family="TPU", model="hyperelastic", density=ip("density"),
        E0=ip("E0"), E_inf=ip("E_inf"), eps_soft=ip("eps_soft"), uts=ip("uts"),
        elong_break=ip("elong_break"), tear_energy=ip("tear_energy"),
        kz_strength=ip("kz_strength"), kz_strain=ip("kz_strain"), shore=f"{shore_A:g}A",
        source="interpolated from Shore-A table - calibrate with your prints")


def get_material(name: str) -> Material:
    mats, _, shore = load_library()
    if name in mats:
        return mats[name]
    # TPU_92A style names that are not in the library -> interpolate
    up = name.upper()
    if up.startswith("TPU_") and up.endswith("A"):
        try:
            return tpu_from_shore(float(up[4:-1]), shore)
        except ValueError:
            pass
    raise KeyError(f"Unknown material '{name}'. Known: {', '.join(sorted(mats))} "
                   f"(or any TPU_<shore>A, e.g. TPU_92A)")


def get_interface(mat_a: Material, mat_b: Material) -> dict:
    """Bond strength data for a multi-material interface."""
    _, inter, _ = load_library()
    keys = [f"{mat_a.name}-{mat_b.name}", f"{mat_b.name}-{mat_a.name}",
            f"{mat_a.family}-{mat_b.family}", f"{mat_b.family}-{mat_a.family}"]
    for k in keys:
        if k in inter:
            d = dict(inter[k])
            d["key"] = k
            return d
    return {"key": "default", "bond_strength": 3.0, "Kt": 1.5,
            "source": "generic placeholder - measure with butt-joint coupons"}


def list_materials():
    mats, inter, _ = load_library()
    lines = ["Materials:"]
    lines += ["  " + m.summary() for m in mats.values()]
    lines.append("Interfaces (multi-material bond strength):")
    for k, v in inter.items():
        lines.append(f"  {k:<14s} bond={v.get('bond_strength')} MPa, Kt={v.get('Kt')}  ({v.get('source','')})")
    lines.append("Any TPU_<shore>A (e.g. TPU_92A) is interpolated from the Shore table.")
    return "\n".join(lines)


if __name__ == "__main__":
    print(list_materials())
