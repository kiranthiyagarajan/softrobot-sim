"""
Improve the model with data from your own test prints.

Each command creates/updates a calibrated material "<base>@<tag>" in
data/materials_user.toml. Use it in a part config:   [materials]  1 = "TPU_95A@x1c_230C"

  1) Tensile coupons (do these first; one CSV per coupon orientation)
     python calibrate.py tensile --data test_data/tensile_xy.csv --material TPU_95A --tag x1c_230C --orientation xy
     python calibrate.py tensile --data test_data/tensile_z.csv  --material TPU_95A --tag x1c_230C --orientation z

  2) Bend test of a printed robot (load vs. tip angle) - fits stiffness (and tendon friction)
     python calibrate.py bending --model my_tdcr.gcode.3mf --data test_data/bend.csv --tag x1c_230C --fit-friction

  3) A printed robot failed (layer split, tear, rupture, debond) at a known load
     python calibrate.py failure --model my_tdcr.gcode.3mf --load 34 --mode layer_separation --tag x1c_230C

  4) Multi-material butt-joint coupons (TPU glued-by-printing to PLA/PETG)
     python calibrate.py interface --data test_data/bond_tpu_pla.csv --soft TPU --stiff PLA

  5) Hold test: constant load, tip angle vs time (creep)
     python calibrate.py creep --model my_tdcr.gcode.3mf --data hold.csv --load 10 --tag x1c_230C

  6) A printed robot cycled 0 -> load failed after N cycles (fatigue)
     python calibrate.py fatigue --model my_tdcr.gcode.3mf --load 12 --cycles 25000 --tag x1c_230C

CSV templates are in test_data/templates/.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from softrobot_sim import calibrate as C


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tensile"); t.add_argument("--data", required=True); t.add_argument("--material", required=True)
    t.add_argument("--tag", required=True); t.add_argument("--orientation", default="xy", choices=["xy", "z"])
    t.add_argument("--area", type=float); t.add_argument("--gauge", type=float)
    b = sub.add_parser("bending"); b.add_argument("--model", required=True); b.add_argument("--data", required=True)
    b.add_argument("--tag", required=True); b.add_argument("--config"); b.add_argument("--fit-friction", action="store_true")
    b.add_argument("--plot", default=None, help="save measured vs model plot (png)")
    f = sub.add_parser("failure"); f.add_argument("--model", required=True); f.add_argument("--load", type=float, required=True)
    f.add_argument("--mode", required=True); f.add_argument("--tag", required=True); f.add_argument("--config")
    i = sub.add_parser("interface"); i.add_argument("--data", required=True); i.add_argument("--soft", default="TPU")
    i.add_argument("--stiff", required=True)
    c = sub.add_parser("creep"); c.add_argument("--model", required=True); c.add_argument("--data", required=True)
    c.add_argument("--load", type=float, required=True); c.add_argument("--tag", required=True); c.add_argument("--config")
    g = sub.add_parser("fatigue"); g.add_argument("--model", required=True); g.add_argument("--load", type=float, required=True)
    g.add_argument("--cycles", type=float, required=True); g.add_argument("--tag", required=True); g.add_argument("--config")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    from softrobot_sim import progress as prog
    prog.utf8_output()
    if a.cmd == "list":
        return _run(a)
    with prog.terminal(), prog.stage(0.0, 1.0, f"Fitting the {a.cmd} calibration", indeterminate=True):
        return _run(a)


def _run(a):
    if a.cmd == "tensile":
        C.tensile(a.data, a.material, a.tag, a.orientation, a.area, a.gauge)
    elif a.cmd == "bending":
        r = C.fit_bending(a.model, a.data, a.tag, a.config, a.fit_friction)
        png = a.plot or f"results/calibration_{a.tag}_{Path(a.model).name.split('.')[0]}.png"
        Path(png).parent.mkdir(parents=True, exist_ok=True)
        from softrobot_sim.report import plt   # dark figure style
        fig, ax = plt.subplots(figsize=(6, 4))
        ax.plot(r["loads"], r["measured"], "s", color="#f2f2f2", mfc="none", label="test print")
        ax.plot(r["loads"], r["pred_before"], "--", color="#8a8a8a", label=f"model before (RMS {r['rms_before']:.1f} deg)")
        ax.plot(r["loads"], r["pred_after"], "-o", ms=3, color="#f58113", label=f"calibrated (RMS {r['rms_after']:.1f} deg)")
        ax.set_xlabel("load"); ax.set_ylabel("tip angle [deg]"); ax.grid(alpha=.3); ax.legend(fontsize=8)
        fig.tight_layout(); fig.savefig(png, dpi=130)
        print(f"plot: {png}")
    elif a.cmd == "failure":
        C.fit_failure(a.model, a.load, a.mode, a.tag, a.config)
    elif a.cmd == "interface":
        C.interface(a.data, a.soft, a.stiff)
    elif a.cmd == "creep":
        C.fit_creep(a.model, a.data, a.load, a.tag, a.config)
    elif a.cmd == "fatigue":
        C.fit_fatigue(a.model, a.load, a.cycles, a.tag, a.config)
    elif a.cmd == "list":
        from softrobot_sim.materials import list_materials
        print(list_materials())
    return 0


if __name__ == "__main__":
    sys.exit(main())
