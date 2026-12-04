"""
Verification: the rod solver against problems with exact or independently computed answers.

Each case uses linear-elastic material (so the textbook formula applies) and a uniform section
built with the same Section class the part pipeline uses. The tolerance is stated per case.

  A1  tendon, no friction        -> constant curvature  kappa = F r / EI, tip angle = kappa L
  A2  tendon with friction       -> theta(s) = ln(1 + mu k s) / mu,   k = F r / EI   (capstan + bending)
  A3  large-deflection cantilever, dead tip load (elastica, independent scipy BVP solution)
  A4  self-weight cantilever, small deflection  -> delta = q L^4 / (8 EI)
  A5  pressurised off-centre cavity (follower)   -> kappa = p A_c e / EI
  A6  TPU + PLA bilayer section stiffness        -> transformed-section formula
  A7  axial follower compression                 -> eps0 = -F / EA
  -- 3-D solver (rod3d) --
  A8  tendon at any angle around the axis        -> same arc, bent toward the tendon
  A9  torsion of a circular rod                  -> twist = T L / (G J), G = E/3, J = pi D^4 / 32
  A10 out-of-plane large-deflection cantilever   -> elastica about the section's other axis
  A11 two segments (tendon ending mid-length + full-length tendon at 90 deg)
                                                 -> tip frame = exp(L/2 u_a) exp(L/2 u_b)
  A12 3-D solver reduces to the planar solver (printed notched TDCR, 5 and 15 N)

    python validation/verify_analytic.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.integrate import solve_bvp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from softrobot_sim.materials import get_material                       # noqa: E402
from softrobot_sim.section import Section, rect, circle                 # noqa: E402
from softrobot_sim.rod import Rod, Element, LoadCase, Tendon            # noqa: E402
from softrobot_sim.rod3d import Rod3D, LoadCase3D, Tendon3D, expm_so3, hat, fibers2d  # noqa: E402

E_TPU = 26.0
LIN = get_material("TPU_95A").copy(name="linear_26MPa", model="elastoplastic", E=E_TPU, yield_stress=1e9,
                                   hardening=0.0)
LIN_PLA = get_material("PLA").copy(name="linear_PLA", yield_stress=1e9)


def rect_section(h, w, mat=LIN, ny=241, nz=41):
    return Section("rect", (-h / 2, h / 2), (-w / 2, w / 2), ny=ny, nz=nz).add(rect(-h / 2, h / 2, -w / 2, w / 2),
                                                                              mat).finalize()


def uniform_rod(sec, L, base_angle=90.0, ds=0.25):
    return Rod([Element(0.0, L, sec, "body")], base_angle_deg=base_angle, ds_max=ds)


results = []


def check(name, model, ref, tol, unit=""):
    err = (model - ref) / ref if ref != 0 else model - ref
    ok = abs(err) <= tol
    results.append(dict(case=name, model=float(model), reference=float(ref), rel_error=float(err), tol=tol, ok=bool(ok)))
    print(f"  {'PASS' if ok else 'FAIL'}  {name:58s} model {model:11.5g}  ref {ref:11.5g} {unit:4s} "
          f"err {100 * err:+7.3f} %  (tol {100 * tol:.2g} %)")


def a1_tendon_constant_curvature():
    print("A1 tendon without friction -> circular arc")
    sec = rect_section(4.0, 10.0)
    L, r = 100.0, 1.8
    rod = uniform_rod(sec, L)
    for F in (0.5, 5.0, 30.0):
        sol = rod.solve(LoadCase(tendons=[Tendon(F, r, 0.0)]))
        ref = math.degrees(F * r / sec.EI0 * L)
        check(f"tip angle, F={F} N", abs(sol.tip_angle_deg), ref, 2e-3, "deg")


def a2_tendon_friction():
    print("A2 tendon with capstan friction -> theta(s) = ln(1 + mu k s)/mu")
    sec = rect_section(4.0, 10.0)
    L, r, F = 100.0, 1.8, 4.0
    rod = uniform_rod(sec, L, ds=0.1)
    for mu in (0.1, 0.3):
        sol = rod.solve(LoadCase(tendons=[Tendon(F, r, mu)]))
        k = F * r / sec.EI0
        ref = math.degrees(math.log(1 + mu * k * L) / mu)
        check(f"tip angle, mu={mu}", abs(sol.tip_angle_deg), ref, 5e-3, "deg")
        check(f"tendon tension at tip, mu={mu}", float(sol.tendon_force[-1]),
              F * math.exp(-mu * math.radians(abs(sol.tip_angle_deg))), 5e-3, "N")


def elastica(alpha):
    """Horizontal cantilever, vertical dead load P at the tip, alpha = P L^2 / EI (inextensible)."""
    s = np.linspace(0, 1, 401)

    def f(s, y):                       # y = [theta, theta', x, z]
        return np.vstack([y[1], -alpha * np.cos(y[0]), np.cos(y[0]), np.sin(y[0])])

    def bc(ya, yb):
        return np.array([ya[0], yb[1], ya[2], ya[3]])

    y0 = np.zeros((4, s.size)); y0[2] = s
    sol = solve_bvp(f, bc, s, y0, tol=1e-10, max_nodes=200000)
    assert sol.success
    th, _, x, z = sol.sol(1.0)
    return abs(th), x, abs(z)          # tip rotation, horizontal position, deflection / L


def a3_large_deflection_cantilever():
    print("A3 large-deflection cantilever (elastica) vs independent BVP")
    h, w, L = 2.0, 10.0, 100.0
    sec = rect_section(h, w, ny=161)
    rod = uniform_rod(sec, L, base_angle=0.0, ds=0.25)
    for alpha in (0.5, 2.0, 5.0, 10.0):
        P = alpha * sec.EI0 / L ** 2
        sol = rod.solve(LoadCase(tip_force=(0.0, -P)))
        th, x, dz = elastica(alpha)
        check(f"tip deflection/L, PL^2/EI={alpha}", -sol.y[-1] / L, dz, 3e-3)
        check(f"tip x/L,          PL^2/EI={alpha}", sol.x[-1] / L, x, 3e-3)
        check(f"tip rotation,     PL^2/EI={alpha}", abs(sol.tip_angle_deg), math.degrees(th), 3e-3, "deg")


def a4_self_weight():
    print("A4 self-weight cantilever, small deflection")
    mat = LIN.copy(name="linear_heavy", E=2000.0, density=1200.0)
    h, w, L = 2.0, 10.0, 100.0
    sec = rect_section(h, w, mat=mat)
    rod = uniform_rod(sec, L, base_angle=0.0, ds=0.25)
    sol = rod.solve(LoadCase(gravity=(0.0, -9.81)))
    q = sec.mass_per_len * 9.81                       # N/mm  (mass_per_len in kg/mm)
    check("tip deflection", -sol.y[-1], q * L ** 4 / (8 * sec.EI0), 5e-3, "mm")


def a5_pressure_cavity():
    print("A5 pressurised off-centre cavity (follower load)")
    D, dc, e, L = 12.0, 4.0, 2.5, 80.0
    sec = Section("tube", (-D / 2, D / 2), (-D / 2, D / 2), ny=241, nz=241)
    sec.add(circle(0, 0, D / 2), LIN).cavity(circle(e, 0, dc / 2)).finalize()
    rod = uniform_rod(sec, L)
    p = 0.02                                          # MPa = 20 kPa
    sol = rod.solve(LoadCase(pressure=p))
    yc = sec.y_c
    ref = math.degrees(p * sec.cavity_area * abs(sec.cavity_y - yc) / sec.EI0 * L)
    check("tip angle, p=20 kPa", abs(sol.tip_angle_deg), ref, 5e-3, "deg")
    A = math.pi * (D ** 2 - dc ** 2) / 4
    ybar = -(math.pi * dc ** 2 / 4) * e / A
    I = math.pi * D ** 4 / 64 + (math.pi * D ** 2 / 4) * ybar ** 2 \
        - (math.pi * dc ** 4 / 64 + (math.pi * dc ** 2 / 4) * (e - ybar) ** 2)
    check("section EI of tube with offset cavity vs formula", sec.EI0, E_TPU * I, 1e-2, "Nmm2")


def a6_bilayer():
    print("A6 TPU + PLA bilayer section (transformed section)")
    t1, t2, w = 3.0, 0.6, 10.0                        # TPU 3 mm on top of PLA 0.6 mm
    sec = Section("bilayer", (-t2, t1), (-w / 2, w / 2), ny=360, nz=41)
    sec.add(rect(0, t1, -w / 2, w / 2), LIN).add(rect(-t2, 0, -w / 2, w / 2), LIN_PLA).finalize()
    E1, E2 = E_TPU, LIN_PLA.initial_modulus()
    A1, A2 = t1 * w, t2 * w
    y1, y2 = t1 / 2, -t2 / 2
    yc = (E1 * A1 * y1 + E2 * A2 * y2) / (E1 * A1 + E2 * A2)
    EI = E1 * (w * t1 ** 3 / 12 + A1 * (y1 - yc) ** 2) + E2 * (w * t2 ** 3 / 12 + A2 * (y2 - yc) ** 2)
    check("neutral axis position", sec.y_c, yc, 1e-2, "mm")
    check("bending stiffness EI", sec.EI0, EI, 1e-2, "Nmm2")


def a7_axial():
    print("A7 axial follower compression")
    sec = rect_section(4.0, 10.0)
    rod = uniform_rod(sec, 100.0)
    F = 3.0
    sol = rod.solve(LoadCase(tendons=[Tendon(F, 0.0, 0.0)]))
    check("axial strain", float(np.mean(sol.eps0)), -F / sec.EA0, 2e-3)


def circle_section(D, mat=LIN, n=161):
    return Section("circle", (-D / 2, D / 2), (-D / 2, D / 2), ny=n, nz=n).add(circle(0, 0, D / 2), mat).finalize()


def a8_tendon_any_angle():
    print("A8 3-D: tendon at any angle around the axis -> same arc, bent toward the tendon")
    D, L, r, F = 6.0, 100.0, 2.0, 2.0
    sec = circle_section(D)
    rod = Rod3D([Element(0.0, L, sec, "body")], 90.0, ds_max=0.5)
    EI = fibers2d(sec).EIy
    ref = math.degrees(F * r / EI * L)
    for a in (30.0, 135.0):
        y, z = r * math.cos(math.radians(a)), r * math.sin(math.radians(a))
        sol = rod.solve(LoadCase3D(tendons=[Tendon3D(F, y, z)]))
        check(f"tip angle, tendon at {a:g} deg", sol.tip_angle_deg, ref, 3e-3, "deg")
        check(f"bending direction, tendon at {a:g} deg", sol.bend_direction_deg, a, 1e-3, "deg")


def a9_torsion():
    print("A9 3-D: torsion of a circular rod")
    D, L, T = 6.0, 100.0, 20.0
    sec = circle_section(D)
    rod = Rod3D([Element(0.0, L, sec, "body")], 90.0, ds_max=0.5)
    axis = rod.R0[:, 2]
    sol = rod.solve(LoadCase3D(tip_moment=tuple(T * axis)))
    GJ = E_TPU / 3.0 * math.pi * D ** 4 / 32
    check("twist angle, T=20 N mm", sol.twist_deg, math.degrees(T * L / GJ), 1e-2, "deg")


def a10_out_of_plane_elastica():
    print("A10 3-D: large-deflection cantilever loaded out of the planar bending plane")
    h, w, L = 4.0, 2.0, 100.0                          # bends about its weak axis (thickness w along z)
    sec = rect_section(h, w, ny=81, nz=81)
    rod = Rod3D([Element(0.0, L, sec, "body")], 0.0, ds_max=0.25)
    EIw = E_TPU * h * w ** 3 / 12
    for alpha in (2.0, 5.0):
        P = alpha * EIw / L ** 2
        sol = rod.solve(LoadCase3D(tip_force=(0.0, 0.0, -P)))
        th, x, dz = elastica(alpha)
        check(f"tip deflection/L, PL^2/EI={alpha}", -sol.tip[2] / L, dz, 5e-3)
        check(f"tip x/L,          PL^2/EI={alpha}", sol.tip[0] / L, x, 5e-3)


def a11_two_segments():
    print("A11 3-D: tendon ending mid-length + full-length tendon at 90 deg")
    D, L, r = 6.0, 100.0, 2.0
    sec = circle_section(D)
    rod = Rod3D([Element(0.0, L / 2, sec, "seg1"), Element(L / 2, L, sec, "seg2")], 90.0, ds_max=0.5)
    EI = fibers2d(sec).EIy
    F1, F2 = 1.5, 0.8
    sol = rod.solve(LoadCase3D(tendons=[Tendon3D(F1, r, 0.0, s_end=L / 2), Tendon3D(F2, 0.0, r)]))
    ua = np.array([-F2 * r / EI, F1 * r / EI, 0.0])
    ub = np.array([-F2 * r / EI, 0.0, 0.0])
    Rt = rod.R0 @ expm_so3(L / 2 * ua) @ expm_so3(L / 2 * ub)
    err = math.degrees(math.acos(np.clip(Rt[:, 2] @ sol.tip_direction, -1, 1)))
    ref = math.degrees(math.acos(np.clip(rod.R0[:, 2] @ Rt[:, 2], -1, 1)))
    check("tip tangent angle vs composed rotations", sol.tangent_angle_deg, ref, 3e-3, "deg")
    check("tip tangent direction error [deg]", ref + err, ref, 3e-3)


def a12_planar_reduction():
    print("A12 3-D solver vs planar solver on a printed notched TDCR (nonlinear TPU, contact)")
    from softrobot_sim.loader import load_toml
    from softrobot_sim.tdcr import TDCRModel
    m = TDCRModel(load_toml(ROOT / "designs" / "tdcr_notched_tpu95.toml"))
    r3 = Rod3D.from_planar(m.rod)
    for F in (5.0, 15.0):
        sp = m.rod.solve(LoadCase(tendons=[Tendon(F, m.r_t, m.mu)]))
        s3 = r3.solve(LoadCase3D(tendons=[Tendon3D(F, m.r_t, 0.0, m.mu)]))
        check(f"tip angle, F={F} N", s3.tip_angle_deg, sp.tip_angle_deg, 5e-3, "deg")


def main():
    for f in (a1_tendon_constant_curvature, a2_tendon_friction, a3_large_deflection_cantilever, a4_self_weight,
              a5_pressure_cavity, a6_bilayer, a7_axial, a8_tendon_any_angle, a9_torsion,
              a10_out_of_plane_elastica, a11_two_segments, a12_planar_reduction):
        f()
    n_ok = sum(r["ok"] for r in results)
    print(f"\n{n_ok}/{len(results)} checks passed")
    out = ROOT / "validation" / "results_analytic.json"
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
