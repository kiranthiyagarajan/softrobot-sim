"""
Cross-check of the rod / tendon solver against an independent Cosserat-rod code (PyElastica).

Same robot for both: the CoLI TDCR (examples/files/coli_tdcr_h2d.gcode.3mf) with linear-elastic
materials (TPU 26 MPa, PLA 3000 MPa) so that PyElastica's linear constitutive law represents it
exactly. The per-slice bending and axial stiffness EI(s), EA(s) come from this simulator's
sections of the sliced file and are compliance-averaged onto 2 mm elements; both solvers get that
identical piecewise profile (disks ~1e5 times stiffer than the hourglass necks).

Tendon at offset r, no friction, anchored at the tip. In PyElastica it is applied as the exact
equivalent loads of a tendon running parallel to the centreline: nodal forces F (t_i - t_{i-1})
along the rod, -F t at the tip and a tip couple r d1 x (-F t). PyElastica is dynamic, so it is run
to rest with damping; element inertias are scaled to the local stiffness (mass scaling - the static
answer does not depend on mass).

Both solvers are made nearly inextensible (EA x 100) for the comparison: PyElastica scales its bending
law with the cube of the axial stretch, this simulator uses curvature per undeformed length; both
are valid extensible-rod models, and they differ by about 3 F/EA (0.6 % for a uniform-rod test
with F/EA = 0.2 %). PyElastica also lumps bending at the n-1 joints between elements; here the
first and last elements are the rigid base and tip disks, so that has no effect.

Also reported: this simulator on the full 0.4 mm slice model (real EA) vs. the 2 mm profile.

    pip install pyelastica
    python validation/crosscheck_pyelastica.py [--vm-cache path.pkl]
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from softrobot_sim import loader                                         # noqa: E402
from softrobot_sim.materials import get_material                         # noqa: E402
from softrobot_sim.part_model import PartModel                           # noqa: E402
from softrobot_sim.part_study import PartStudy                           # noqa: E402
from softrobot_sim.section import Section, rect                          # noqa: E402
from softrobot_sim.rod import Rod, Element, LoadCase, Tendon             # noqa: E402

FILE = ROOT / "examples" / "files" / "coli_tdcr_h2d.gcode.3mf"
FORCES = [2.0, 8.0, 15.0]
AXIAL_SCALE = 100.0    # both solvers nearly inextensible (see docstring)
DX = 2.0
MAX_IT = 100000


def linear_overrides():
    tpu = get_material("TPU_95A").copy(name="TPU_95A", model="elastoplastic", E=26.0, yield_stress=1e9)
    pla = get_material("PLA").copy(name="PLA", yield_stress=1e9)
    return {"TPU_95A": tpu, "PLA": pla}


def full_model(vm_cache):
    ucfg = loader.load_toml(loader.find_config(FILE))
    ucfg.setdefault("tendons", {})["friction_mu"] = 0.0
    if vm_cache and Path(vm_cache).exists():
        vm = pickle.load(open(vm_cache, "rb"))
    else:
        vm = loader.voxelise_file(FILE, ucfg)
    pm = PartModel(vm, loader.merge_cfg(ucfg), material_overrides=linear_overrides())
    return pm


def coarse_profile(pm):
    s0 = np.array([el.s0 for el in pm.elements]); s1 = np.array([el.s1 for el in pm.elements])
    EI = np.array([el.section.EI0 for el in pm.elements]); EA = np.array([el.section.EA0 for el in pm.elements])
    L = s1[-1]
    n = int(round(L / DX))
    edges = np.linspace(0, L, n + 1)
    EIc, EAc = np.zeros(n), np.zeros(n)
    for k in range(n):
        a, b = edges[k], edges[k + 1]
        ov = np.clip(np.minimum(s1, b) - np.maximum(s0, a), 0, None)
        m = ov > 0
        EIc[k] = (b - a) / np.sum(ov[m] / EI[m])
        EAc[k] = (b - a) / np.sum(ov[m] / EA[m])
    return edges, EIc, EAc


def ours_on_profile(edges, EIc, EAc, r):
    E = 26.0
    mat = get_material("TPU_95A").copy(name="lin", model="elastoplastic", E=E, yield_stress=1e9)
    els = []
    for k in range(len(EIc)):
        h = math.sqrt(12 * EIc[k] / EAc[k]); b = EAc[k] / (E * h)
        sec = Section(f"e{k}", (-h / 2, h / 2), (-b / 2, b / 2), ny=401, nz=3).add(
            rect(-h / 2, h / 2, -b / 2, b / 2), mat).finalize()
        els.append(Element(edges[k], edges[k + 1], sec))
    rod = Rod(els, base_angle_deg=0.0, ds_max=0.25)
    out = []
    for F in FORCES:
        sol = rod.solve(LoadCase(tendons=[Tendon(F, r, 0.0)]))
        out.append(dict(F=F, tip_deg=abs(sol.tip_angle_deg), tip=[float(sol.x[-1]), float(abs(sol.y[-1]))]))
    return out


def ours_full(pm, r):
    st = PartStudy(pm)
    out = []
    for F in FORCES:
        sol = pm.rod.solve(st.load_case(F))
        p = sol.tip - np.array([sol.x[0], sol.y[0]])
        th0 = sol.theta[0]
        R = np.array([[math.cos(-th0), -math.sin(-th0)], [math.sin(-th0), math.cos(-th0)]])
        q = R @ p
        out.append(dict(F=F, tip_deg=abs(sol.tip_angle_deg), tip=[float(q[0]), float(abs(q[1]))]))
    return out


def elastica_on_profile(edges, EIc, EAc, r):
    import elastica as ea

    class Sim(ea.BaseSystemCollection, ea.Constraints, ea.Forcing, ea.Damping):
        pass

    n = len(EIc)
    L = float(edges[-1])
    dx = L / n
    sim = Sim()
    rod = ea.CosseratRod.straight_rod(n, np.zeros(3), np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]),
                                      L, 5.0, 1e-9, youngs_modulus=26.0, shear_modulus=26.0 / 2.8)
    # identical stiffness profile: bending at Voronoi points (series springs), axial/shear on elements
    EIv = 2.0 / (1.0 / EIc[:-1] + 1.0 / EIc[1:])
    rod.bend_matrix[:] = 0.0
    rod.bend_matrix[0, 0, :] = EIv; rod.bend_matrix[1, 1, :] = EIv; rod.bend_matrix[2, 2, :] = EIv
    S = 20.0 * EAc / AXIAL_SCALE                        # near-rigid in shear (Kirchhoff, like this simulator)
    rod.shear_matrix[:] = 0.0
    rod.shear_matrix[0, 0, :] = S; rod.shear_matrix[1, 1, :] = S; rod.shear_matrix[2, 2, :] = EAc
    # mass scaling (static answer is mass-independent): nodal mass from the local bending stiffness,
    # bounded so that the stiff shear/axial springs stay below omega = 8 (stable with dt = 0.1)
    EIe = np.r_[EIv[0], np.maximum(EIv[:-1], EIv[1:]), EIv[-1]]          # per element
    k_b = EIe / dx ** 3
    k_s = np.maximum(S, EAc) / dx / 64.0
    k_n = np.maximum(k_b, k_s)
    m_node = np.zeros(n + 1); m_node[:-1] += 0.5 * k_n; m_node[1:] += 0.5 * k_n
    rod.mass[:] = m_node
    J = np.maximum(EIe / dx, S * dx / 4.0)             # rotational inertia also covers the shear coupling
    rod.mass_second_moment_of_inertia[:] = 0.0
    rod.inv_mass_second_moment_of_inertia[:] = 0.0
    for a in range(3):
        rod.mass_second_moment_of_inertia[a, a, :] = J
        rod.inv_mass_second_moment_of_inertia[a, a, :] = 1.0 / J
    sim.append(rod)
    sim.constrain(rod).using(ea.OneEndFixedBC, constrained_position_idx=(0,), constrained_director_idx=(0,))

    state = {"F": 0.0}

    class TendonLoad(ea.NoForces):
        def apply_forces(self, system, time=0.0):
            F = state["F"]
            t = system.tangents
            f = system.external_forces
            f[:, 1:-1] += F * (t[:, 1:] - t[:, :-1])
            f[:, -1] += -F * t[:, -1]
            f[:, 0] += F * t[:, 0]

        def apply_torques(self, system, time=0.0):
            F = state["F"]
            Q = system.director_collection[:, :, -1]
            c = np.cross(r * Q[0], -F * system.tangents[:, -1])
            system.external_torques[:, -1] += Q @ c

    sim.add_forcing_to(rod).using(TendonLoad)
    sim.finalize()
    stepper = ea.PositionVerlet()
    dt = 0.1
    t = 0.0
    out = []

    def tip_angle():
        tv = rod.tangents[:, -1]
        a = math.degrees(math.atan2(tv[1], tv[0]))
        return a if a >= -1e-9 else a + 360.0

    Jd = rod.mass_second_moment_of_inertia[0, 0, :]

    def kinetic():
        v, w = rod.velocity_collection, rod.omega_collection
        return float(np.sum(m_node * np.sum(v * v, 0)) + np.sum(Jd * np.sum(w * w, 0)))

    for F in FORCES:
        state["F"] = F
        # dynamic relaxation with kinetic damping: zero all velocities at every kinetic-energy peak
        ke_prev, last, steps, drift = 0.0, tip_angle(), 0, float("nan")
        for it in range(MAX_IT):
            for _ in range(20):
                t = stepper.step(sim, t, dt)
            steps += 20
            ke = kinetic()
            if ke < ke_prev:
                rod.velocity_collection[:] = 0.0
                rod.omega_collection[:] = 0.0
                ke = 0.0
            ke_prev = ke
            if it % 500 == 499:
                a = tip_angle()
                drift = a - last                      # tip-angle change over the last 10,000 steps
                if abs(drift) < 1e-6:
                    break
                last = a
        pos = rod.position_collection[:, -1]
        th = tip_angle()
        out.append(dict(F=F, tip_deg=th, tip=[float(pos[0]), float(pos[1])], steps=steps,
                        drift_deg_per_10k_steps=float(drift), converged=bool(abs(drift) < 1e-6)))
        print(f"  PyElastica F={F:5.1f} N: tip angle {th:8.3f} deg, tip ({pos[0]:.2f}, {pos[1]:.2f}) mm "
              f"[{steps} steps, last drift {drift:+.2e} deg / 10k steps]", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm-cache", default=None)
    args = ap.parse_args()
    t0 = time.time()
    pm = full_model(args.vm_cache)
    neck = min(pm.elements, key=lambda el: el.section.EI0)
    r = abs(float(neck.meta["tendon_y"][0]) - float(neck.section.y_c))
    edges, EIc, EAc = coarse_profile(pm)
    EAc = EAc * AXIAL_SCALE
    print(f"profile: {len(EIc)} elements of {DX} mm, EI {EIc.min():.3g} .. {EIc.max():.3g} N mm^2, tendon r={r:.2f} mm")
    full = ours_full(pm, r)
    ours = ours_on_profile(edges, EIc, EAc, r)
    ela = elastica_on_profile(edges, EIc, EAc, r)
    rows = []
    print("\n   F [N] | this sim, 2 mm profile | PyElastica, same profile | diff angle | diff tip pos | this sim, full 0.4 mm model")
    for a, b, c in zip(ours, ela, full):
        dpos = math.hypot(a["tip"][0] - b["tip"][0], a["tip"][1] - b["tip"][1])
        rows.append(dict(F=a["F"], ours_profile=a, pyelastica=b, ours_full=c,
                         angle_diff_deg=a["tip_deg"] - b["tip_deg"], tip_pos_diff_mm=dpos))
        print(f"  {a['F']:6.1f} | {a['tip_deg']:9.3f} deg            | {b['tip_deg']:9.3f} deg              | "
              f"{a['tip_deg'] - b['tip_deg']:+7.3f} deg | {dpos:7.3f} mm  | {c['tip_deg']:9.3f} deg")
    out = ROOT / "validation" / "results_pyelastica.json"
    out.write_text(json.dumps(dict(r=r, dx=DX, rows=rows, seconds=round(time.time() - t0)), indent=1), encoding="utf-8")
    print(f"\nwritten {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
