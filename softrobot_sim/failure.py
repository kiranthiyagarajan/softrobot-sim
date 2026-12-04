"""
Stress concentration and failure assessment for printed soft robots.

For every integration point along the rod we take the section strains and
check the outer fibres of every material:

  rupture            in-plane (along-raster) break: strain / stress vs. bulk limits
  layer_separation   stress normal to the layer planes vs. interlayer strength
                     (includes the layer-valley micro-notch factor layer_Kt)
  tearing            Rivlin-Thomas tearing energy T = 2 k W c from a defect of
                     size c (weld-line notch for interlayer cracks), vs. T_c
  interlayer_shear   transverse shear acting on layer planes
  debond             multi-material interface (TPU <-> PLA/PETG) normal stress
  tendon_cutting     tendon contact pressure on its guide (wear / cut-through risk)

Utilisation = demand / capacity. >= 1 means failure is predicted.
Geometric stress concentrations (notch roots, shoulders/fillets) use Kt from
Neuber's notch formulas and local strain from Neuber's rule on the real
(nonlinear) material curve.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

MODES = ["rupture", "layer_separation", "tearing", "interlayer_shear", "debond", "tendon_cutting"]
MODE_LABEL = {
    "rupture": "Bulk rupture (along filament)",
    "layer_separation": "Layer-line separation",
    "tearing": "Tear growth from defect",
    "interlayer_shear": "Interlayer shear",
    "debond": "Multi-material debond",
    "tendon_cutting": "Tendon cutting guide",
    "corner_layer_separation": "Chamber-corner layer separation",
    "wall_rupture": "Chamber-wall rupture",
    "wall_layer_separation": "Chamber-wall layer separation",
    "ballooning": "Wall ballooning instability",
    "anchor_pullout": "Tendon anchor pull-through",
}


# ----------------------------------------------------------------- Kt formulas
def kt_notch_bending(depth, root_radius, ligament_half):
    """Neuber's combined formula for a U-notch in bending (shallow + deep notch)."""
    t = max(depth, 1e-9)
    r = max(root_radius, 1e-3)
    a = max(ligament_half, 1e-6)
    kts = 1.0 + 2.0 * math.sqrt(t / r)
    x = a / r
    sx = math.sqrt(x)
    ktd = 4.0 * x * sx / (3.0 * (sx + (x - 1.0) * math.atan(sx))) if x > 1e-6 else 1.0
    ktd = max(ktd, 1.0)
    if kts <= 1 or ktd <= 1:
        return 1.0
    return 1.0 + (kts - 1.0) * (ktd - 1.0) / math.hypot(kts - 1.0, ktd - 1.0)


def kt_shoulder_bending(step, fillet_radius, ligament_half):
    """Shoulder / fillet transition (approx. 60% of the excess of an equivalent notch)."""
    if step <= 0:
        return 1.0
    return 1.0 + 0.6 * (kt_notch_bending(step, fillet_radius, ligament_half) - 1.0)


def kt_inner_corner(wall_t, corner_radius):
    """Re-entrant corner of a chamber (approximate, Peterson-type)."""
    r = max(corner_radius, 0.05)
    return min(1.0 + 0.5 * math.sqrt(wall_t / r), 4.0)


# ----------------------------------------------------------------- context
@dataclass
class PrintContext:
    layer_normal: tuple = (1.0, 0.0, 0.0)   # body frame: x axial, y bending, z lateral
    layer_height: float = 0.2
    defect_inplane: float = 0.05             # mm, surface defect for in-plane tearing
    defect_interlayer_frac: float = 0.5      # weld-line notch depth = frac * layer height
    shear_strength_factor: float = 0.6       # interlayer shear strength = f * Z-strength
    cut_pressure_factor: float = 0.3         # allowable guide contact pressure = f * UTS
    orientation_name: str = "vertical"


def layer_normal_for(orientation: str, kind="tdcr"):
    o = orientation.lower()
    if o in ("vertical", "standing", "upright", "axial"):
        return (1.0, 0.0, 0.0)
    if o in ("flat_y", "base_down", "flat_bending", "flat_on_back"):
        return (0.0, 1.0, 0.0)
    if o in ("flat_z", "side", "on_side", "flat_side"):
        return (0.0, 0.0, 1.0)
    raise ValueError(f"unknown print orientation '{orientation}'. Use vertical | flat_y | flat_z "
                     f"(pneumatic aliases: standing | base_down | side)")


@dataclass
class Assessment:
    util: dict                       # mode -> array over integration points
    detail: dict                     # mode -> array of strings (location detail)
    extra: dict = field(default_factory=dict)   # mode -> (util, detail) for scalar checks
    s_mid: np.ndarray = None
    local_strain_top: np.ndarray = None
    local_strain_bot: np.ndarray = None
    stress_top: np.ndarray = None
    stress_bot: np.ndarray = None
    fatigue_cycles: np.ndarray = None   # cycles to failure for 0 -> this load -> 0 cycling (fatigue.py)
    fatigue_detail: list = None

    def max_util(self):
        out = {}
        for m, u in self.util.items():
            if len(u) and np.nanmax(u) > 0:
                i = int(np.nanargmax(u))
                out[m] = (float(u[i]), float(self.s_mid[i]), self.detail[m][i])
        for m, (u, d) in self.extra.items():
            out[m] = (float(u), float("nan"), d)
        return out

    def governing(self):
        mu = self.max_util()
        if not mu:
            return None, 0.0
        m = max(mu, key=lambda k: mu[k][0])
        return m, mu[m][0]


def evaluate(rod, sol, ctx: PrintContext) -> Assessment:
    n = np.asarray(ctx.layer_normal, float)
    n = n / np.linalg.norm(n)
    nx2 = n[0] ** 2
    inplane_frac = 1.0 - nx2
    npts = len(sol.s_mid)
    util = {m: np.zeros(npts) for m in MODES}
    detail = {m: [""] * npts for m in MODES}
    eps_top = np.zeros(npts); eps_bot = np.zeros(npts)
    from .fatigue import crack_growth_life, basquin_life, ENDURANCE
    fcyc = np.full(npts, ENDURANCE)
    fdet = [""] * npts

    def fat(i, N, what):
        if N < fcyc[i]:
            fcyc[i] = N
            fdet[i] = what
    sig_top = np.zeros(npts); sig_bot = np.zeros(npts)

    for i in range(npts):
        el = rod.elements[sol.elem[i]]
        sec = el.section
        e0, k = sol.eps0[i], sol.kappa[i]
        meta = el.meta
        best_top = -np.inf; best_bot = -np.inf
        for f in sec.solid_fibers:
            mat = f.material
            soft = mat.is_hyperelastic
            for side, yv in (("+y", f.y.max() + 0.5 * sec.bin_h), ("-y", f.y.min() - 0.5 * sec.bin_h)):
                e_n = e0 - k * yv
                s_n = float(mat.stress(e_n))
                Kt = meta.get("Kt_pos" if side == "+y" else "Kt_neg", 1.0) if soft else 1.0
                if e_n > 0:
                    s_l, e_l = mat.neuber_local(s_n, e_n, Kt)
                    s_l, e_l = float(s_l), float(e_l)
                    # layer valley micro-notches on top of the geometric Kt (interlayer only)
                    s_lz, e_lz = mat.neuber_local(s_n, e_n, Kt * mat.layer_Kt)
                    s_lz, e_lz = float(s_lz), float(e_lz)
                else:
                    s_l, e_l, s_lz, e_lz = s_n, e_n, s_n, e_n
                if side == "+y" and soft:
                    best_top = max(best_top, e_l)
                    if best_top == e_l:
                        sig_top[i] = s_l
                if side == "-y" and soft:
                    best_bot = max(best_bot, e_l)
                    if best_bot == e_l:
                        sig_bot[i] = s_l
                if e_n <= 0:
                    continue
                where = f"{el.kind} {side} surface of {mat.name}" + (f" (Kt={Kt:.2f})" if Kt > 1.001 else "")
                # rupture (in-plane)
                if inplane_frac > 1e-6:
                    u = max(e_l / mat.elong_break, s_l / mat.uts) * inplane_frac if not soft \
                        else (e_l / mat.elong_break) * inplane_frac
                    if u > util["rupture"][i]:
                        util["rupture"][i] = u; detail["rupture"][i] = where
                    if not soft:
                        fat(i, basquin_life(u, mat.basquin_b, mat.fatigue_sf), where + " - stress-life (rupture)")
                # layer separation
                if nx2 > 1e-6:
                    u = max(s_lz / mat.strength_z, e_lz / mat.break_strain_z) * nx2
                    if u > util["layer_separation"][i]:
                        util["layer_separation"][i] = u; detail["layer_separation"][i] = where
                    if not soft:
                        fat(i, basquin_life(u, mat.basquin_b, mat.fatigue_sf), where + " - stress-life (layer separation)")
                # tearing from defects (hyperelastic only)
                if soft:
                    W = float(mat.energy(e_l))
                    kk = math.pi / math.sqrt(1.0 + e_l)
                    T_in = 2 * kk * W * ctx.defect_inplane
                    u_in = T_in / mat.tear_energy * inplane_frac
                    Wz = float(mat.energy(e_lz))
                    kz = math.pi / math.sqrt(1.0 + e_lz)
                    T_z = 2 * kz * Wz * ctx.defect_interlayer_frac * ctx.layer_height
                    u_z = T_z / (mat.tear_energy * mat.kz_tear) * nx2
                    u = max(u_in, u_z)
                    fat(i, crack_growth_life(u_in, ctx.defect_inplane, mat), where + " - surface crack growth")
                    fat(i, crack_growth_life(u_z, ctx.defect_interlayer_frac * ctx.layer_height, mat),
                        where + " - interlayer crack growth")
                    if u > util["tearing"][i]:
                        util["tearing"][i] = u
                        detail["tearing"][i] = where + (" - interlayer crack" if u_z >= u_in else " - surface crack")
                # multi-material interface
                inter = meta.get("interface")
                if inter and mat is inter["soft"]:
                    sig_int = s_n * inter["Kt"]
                    u = sig_int / inter["bond_strength"]
                    fat(i, basquin_life(u, -0.08), f"{inter['key']} interface at {el.kind} ({side}) - bond stress-life")
                    if u > util["debond"][i]:
                        util["debond"][i] = u
                        detail["debond"][i] = f"{inter['key']} interface at {el.kind} ({side})"
        eps_top[i] = best_top if np.isfinite(best_top) else 0
        eps_bot[i] = best_bot if np.isfinite(best_bot) else 0

        # interlayer shear from transverse shear force
        shear_frac = n[0] ** 2 + n[1] ** 2
        if shear_frac > 1e-6 and abs(sol.V[i]) > 0:
            tau, ytau = sec.shear_stress_max(sol.V[i])
            soft_mats = [f.material for f in sec.solid_fibers]
            mat = min(soft_mats, key=lambda m: m.strength_z)
            u = tau * shear_frac / (ctx.shear_strength_factor * mat.strength_z)
            util["interlayer_shear"][i] = u
            detail["interlayer_shear"][i] = f"{el.kind} at y={ytau:.2f} mm"

        # tendon contact pressure on guides
        g = meta.get("guide")
        if g and sol.tendon_force[i] > 0:
            if g["type"] == "continuous":
                q = sol.tendon_force[i] * abs(k) / g["d"]
            else:
                q = sol.tendon_force[i] * abs(k) * g["pitch"] / (g["d"] * g["t"])
            u = q / (ctx.cut_pressure_factor * g["material"].uts)
            util["tendon_cutting"][i] = u
            detail["tendon_cutting"][i] = f"tendon guide in {g['material'].name} ({el.kind}), p={q:.2f} MPa"

    return Assessment(util=util, detail=detail, s_mid=sol.s_mid,
                      local_strain_top=eps_top, local_strain_bot=eps_bot,
                      stress_top=sig_top, stress_bot=sig_bot, fatigue_cycles=fcyc, fatigue_detail=fdet)
