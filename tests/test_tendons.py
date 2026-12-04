"""
Tests for tendon definitions ([[tendon]] tables), the 3-D model of sliced parts with tendons, the
tendon editor endpoints, the design form helpers and new designs from templates.

    python tests/test_tendons.py        (or: python -m pytest tests)

Runs in a throwaway workspace (SOFTROBOT_SIM_HOME); the example files are copied into it.
"""
from __future__ import annotations

import contextlib
import copy
import io
import os
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(tempfile.mkdtemp(prefix="srs_tendon_test_"))
os.environ["SOFTROBOT_SIM_HOME"] = str(HOME)
os.environ["SOFTROBOT_SIM_NO_UPDATE_CHECK"] = "1"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from softrobot_sim import paths, registry, tendons as tdn  # noqa: E402
from softrobot_sim.loader import build  # noqa: E402

UP = paths.WORK / "uploads"
PART = "tdcr_t.gcode.3mf"


def _quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def _part(extra=""):
    """Fresh copy of the sliced example (8 mm notched TDCR with two holes) with extra settings text."""
    UP.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "examples/files/tdcr_tpu95.gcode.3mf", UP / PART)
    text = (ROOT / "examples/files/tdcr_tpu95.toml").read_text(encoding="utf-8")
    (UP / "tdcr_t.toml").write_text(text + extra, encoding="utf-8")
    return UP / PART


def _raises(fn, *words):
    try:
        fn()
    except ValueError as e:
        for w in words:
            assert w in str(e), (w, str(e))
        return str(e)
    raise AssertionError(f"no error ({words})")


DFLT = {"max_force": 20.0, "friction_mu": 0.1, "pretension": 0.0, "knot_diameter": 2.0, "anchor_thickness": 2.0}
HOLES = [{"u": 2.6, "v": 0.0, "s0": 0.0, "s1": 80.0}, {"u": -2.6, "v": 0.0, "s0": 0.0, "s1": 50.0}]


# ---------------------------------------------------------------- parsing
def test_parse_and_validation():
    t, w = tdn.parse([{"angle_deg": 90, "radius": 4, "anchor": 30, "max_force": 5, "friction_mu": 0.3},
                      {"hole": 1}, {"hole": 2}, {"hole": 2, "name": "x", "anchor": "tip"}], 80.0, DFLT, holes=HOLES)
    assert abs(t[0].u) < 1e-9 and abs(t[0].v - 4) < 1e-9 and t[0].anchor == 30 and not t[0].anchor_tip
    assert t[0].mu == 0.3 and t[0].max_force == 5 and t[0].knot == 2.0
    assert t[1].anchor == 80 and t[1].anchor_tip and t[1].name == "T2"
    assert t[2].anchor == 50 and not t[2].anchor_tip                     # tied off where its hole ends
    assert t[3].anchor_tip and any("hole 2 ends" in x for x in w)        # anchored beyond the hole: warned
    segs = tdn.segments(t, 80.0)
    assert [s["s_end"] for s in segs] == [30, 50, 80] and [s["n"] for s in segs] == [1, 1, 2]
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "colour": 1}], 80, DFLT), "unknown key", "colour")
    _raises(lambda: tdn.parse([{"hole": 1}], 80, DFLT, holes=None), "only applies to sliced")
    _raises(lambda: tdn.parse([{"hole": 3}], 80, DFLT, holes=HOLES), "1 .. 2")
    _raises(lambda: tdn.parse([{"radius": 3}], 80, DFLT), "needs a position")
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "anchor": 90}], 80, DFLT), "beyond the robot")
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "anchor": 0}], 80, DFLT), "anchor must be >")
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "name": "a"}, {"angle_deg": 9, "radius": 3, "name": "a"}],
                              80, DFLT), "used twice")
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "max_force": -1}], 80, DFLT), "max_force")
    _raises(lambda: tdn.parse([{"angle_deg": "x", "radius": 3}], 80, DFLT), "must be a number")
    _raises(lambda: tdn.parse({"angle_deg": 0}, 80, DFLT), "list of tables")
    _raises(lambda: tdn.parse([{"angle_deg": 0, "radius": 3, "anchor": "middle"}], 80, DFLT), "distance in mm or")
    _raises(lambda: tdn.parse([{"hole": 1, "angle_deg": 0, "radius": 1}], 80, DFLT, holes=HOLES), "not both")
    # segment = k on designs with [[segments]]
    t, _ = tdn.parse([{"angle_deg": 0, "radius": 3, "segment": 1}], 140, DFLT, segment_ends=[80, 140])
    assert t[0].anchor == 80 and not t[0].anchor_tip
    # two tendons of a segment that are not opposite: warned
    t, _ = tdn.parse([{"angle_deg": 0, "radius": 3}, {"angle_deg": 90, "radius": 3}], 80, DFLT)
    assert any("90 deg apart" in x for x in tdn.check_segments(tdn.segments(t, 80), t))


def test_toml_blocks_round_trip():
    text = ("# header comment\nname = \"x\"\n\n[tendons]\nfriction_mu = 0.1   # keep me\n\n"
            "[[segments]]\nlength = 50\ntendons = 3\n\n# about loads\n[loads]\nsteps = 5\n\n"
            "[[tendon]]\nangle_deg = 1\nradius = 2\n")
    entries = tdn.to_entries([{"name": "A", "angle_deg": 90, "radius": 4, "anchor": 30, "max_force": 20.0,
                               "friction_mu": None}, {"name": "B", "hole": 2, "anchor_tip": True}], DFLT)
    assert entries[0] == {"name": "A", "angle_deg": 90.0, "radius": 4.0, "anchor": 30.0}   # defaults left out
    assert entries[1] == {"name": "B", "hole": 2, "anchor": "tip"}                          # explicit for holes
    out = tdn.replace_blocks(text, tdn.blocks(entries), drop=("tendon", "segments"))
    d = tomllib.loads(out)
    assert "segments" not in d and len(d["tendon"]) == 2 and d["loads"]["steps"] == 5
    assert "# keep me" in out and "# about loads" in out and "# header comment" in out
    again = tdn.replace_blocks(out, tdn.blocks(entries))
    assert again == out                                     # rewriting the same tendons changes nothing
    assert "[[tendon]]" not in tdn.replace_blocks(out, "")  # an empty list removes them


# ---------------------------------------------------------------- design files
def test_design_segments_equal_explicit_tendons():
    d = tomllib.loads((ROOT / "designs/tdcr3d_two_segment.toml").read_text(encoding="utf-8"))
    k, m, _, _ = registry.robot_type("tdcr3d").from_design(copy.deepcopy(d), None)
    e = copy.deepcopy(d)
    tl = []
    for j, sg in enumerate(e.pop("segments")):
        for i in range(sg["tendons"]):
            tl.append({"angle_deg": sg["phase_deg"] + 360 * i / sg["tendons"], "radius": sg["radius"],
                       "segment": None, "anchor": [80.0, 140.0][j], "max_force": sg["max_force"]})
    for t in tl:
        t.pop("segment")
    e["tendon"] = tl
    e["geometry"]["length"] = 140.0
    k2, m2, _, _ = registry.robot_type("tdcr").from_design(e, None)     # [[tendon]] routes to 3-D
    assert k2 == "tdcr3d" and len(m2.segments) == 2
    a = [round(s.angle, 6) for s in m.sweep_result(F_max=8, steps=2, direction_deg=40).steps]
    b = [round(s.angle, 6) for s in m2.sweep_result(F_max=8, steps=2, direction_deg=40).steps]
    assert a == b, (a, b)
    _raises(lambda: registry.robot_type("tdcr3d").from_design({**copy.deepcopy(d), "segments": []}, None),
            "needs [[segments]] or [[tendon]]")
    nolen = copy.deepcopy(e)
    del nolen["geometry"]["length"]
    _raises(lambda: registry.robot_type("tdcr").from_design(nolen, None), "[geometry] length")


# ---------------------------------------------------------------- sliced parts
def test_part_3d_matches_planar_and_segments():
    k, pm, st, _ = _quiet(build, _part(), verbose=False)
    assert not getattr(pm, "is3d", False)
    planar = [s.angle for s in st.sweep(max_load=6, steps=3).steps]
    k, m, st3, _ = _quiet(build, _part("\n[[tendon]]\nhole = 1\n"), verbose=False)
    assert m.is3d and len(m.segments) == 1
    three = [s.angle for s in m.sweep_result(F_max=6, steps=3, direction_deg=m.tendons[0].angle).steps]
    assert max(abs(a - b) for a, b in zip(planar, three)) < 0.2, (planar, three)
    assert m.info and m.s_edges is not None                    # PartModel attributes still reachable
    k, m, _, _ = _quiet(build, _part('\n[[tendon]]\nname = "p"\nhole = 1\nanchor = 40\nmax_force = 5\n'
                                     '\n[[tendon]]\nname = "d"\nhole = 2\nmax_force = 4\n'
                                     '\n[[tendon]]\nname = "f"\nangle_deg = 90\nradius = 3.6\nanchor = 60\n'), verbose=False)
    assert [round(s["s_end"]) for s in m.segments] == [40, 60, 80]
    assert m.tendons[0].path is not None and m.tendons[2].path is None
    s1 = m.sweep_result(steps=2, segment=0, direction_deg=0)
    s2 = m.sweep_result(steps=2, segment=2, direction_deg=180)      # "d", tied off at the tip
    assert s1.steps[-1].angle > 3 and s2.steps[-1].angle > 3
    assert "3-D tendon model: 3 tendon(s), 3 segment(s)" in m.describe()
    _raises(lambda: _quiet(build, _part("\n[[tendon]]\nhole = 5\n"), verbose=False), "hole must be 1 .. 2")


# ---------------------------------------------------------------- server: tendon editor, design form, templates
def test_server_tendon_editor():
    from softrobot_sim import server_api as sa
    S = sa.Session()
    p = _part()
    _quiet(S._build, sa.Job("load"), str(p))
    ed = S.tendon_editor()
    assert ed["axes"] == ["X", "Y"] and len(ed["holes"]) == 2 and ed["boxes"] and not ed["defined"]
    assert [t["hole"] for t in ed["tendons"]] == [1, 2]                 # the automatic tendons
    r = S.save_tendons({"tendons": [{"name": "p", "hole": 1, "anchor": 40, "max_force": 5},
                                    {"name": "d", "hole": 2, "anchor_tip": True, "friction_mu": 0.2}],
                        "defaults": {"max_force": 30}})
    assert r["tendons"] == 2
    cfg = tomllib.loads((UP / "tdcr_t.toml").read_text(encoding="utf-8"))
    assert cfg["tendon"][0] == {"name": "p", "hole": 1, "anchor": 40.0, "max_force": 5.0}
    assert cfg["tendon"][1] == {"name": "d", "hole": 2, "anchor": "tip", "friction_mu": 0.2}
    _quiet(S._build, sa.Job("load"), str(p))
    assert S.is3d and S.model_info()["dir_axes"] == ["X", "Y"]
    info = S.model_info()
    assert len(info["segments3d"]) == 2 and info["tendons3d"][0]["path"] and info["tendons3d"][0]["name"] == "p"
    ed = S.tendon_editor()
    before = (UP / "tdcr_t.toml").read_text(encoding="utf-8")
    S.save_tendons({"tendons": ed["tendons"], "defaults": ed["defaults"]})
    assert (UP / "tdcr_t.toml").read_text(encoding="utf-8") == before   # idempotent
    _raises(lambda: S.save_tendons({"tendons": [{"name": "x", "hole": 9}]}), "hole must be")
    assert (UP / "tdcr_t.toml").read_text(encoding="utf-8") == before   # refused before writing
    _quiet(S._sweep, sa.Job("sweep"), 4, 2, {"direction": 0, "segment": 1})
    assert S.sweep and len(S.sweep.steps) == 3
    S.save_tendons({"tendons": []})                                     # back to the automatic tendon
    _quiet(S._build, sa.Job("load"), str(p))
    assert not S.is3d and "[[tendon]]" not in (UP / "tdcr_t.toml").read_text(encoding="utf-8")
    # design file: the editor lists the [[segments]] tendons and saves them one by one
    shutil.copy(ROOT / "designs/tdcr3d_two_segment.toml", UP / "two.toml")
    _quiet(S._build, sa.Job("load"), str(UP / "two.toml"))
    ed = S.tendon_editor()
    assert ed["axes"] == ["y", "z"] and len(ed["tendons"]) == 6 and ed["segments_table"]
    _raises(lambda: S.save_tendons({"tendons": []}), "at least one tendon")
    S.save_tendons({"tendons": ed["tendons"], "defaults": ed["defaults"]})
    d = tomllib.loads((UP / "two.toml").read_text(encoding="utf-8"))
    assert "segments" not in d and len(d["tendon"]) == 6 and d["geometry"]["length"] == 140.0
    assert "design" in S.model_info()                                   # the Settings tab's design form


def test_templates_and_voxel_design_settings():
    from softrobot_sim import server_api as sa
    S = sa.Session()
    t = S.templates()["templates"]
    assert {x["file"] for x in t} >= {"tdcr3d_two_segment.toml", "pneunet_tpu85_pla.toml"}
    r = S.new_design({"template": "tdcr_notched_tpu95.toml", "name": "my robot!"})
    assert r["path"] == "uploads/my_robot.toml" and (UP / "my_robot.toml").is_file()
    assert S.new_design({"template": "tdcr_notched_tpu95.toml", "name": "my robot"})["path"] == "uploads/my_robot_2.toml"
    assert tomllib.loads((UP / "my_robot.toml").read_text(encoding="utf-8"))["name"] == "my robot"
    _raises(lambda: S.new_design({"template": "../x.toml", "name": "a"}), "unknown template")
    _raises(lambda: S.new_design({"template": "tdcr_notched_tpu95.toml", "name": "///"}), "file name")
    # Settings on a pneumatic design write to [simulation.*], which is what the design reads
    shutil.copy(ROOT / "designs/pneunet_tpu85_pla.toml", UP / "pn.toml")
    _quiet(S._build, sa.Job("load"), str(UP / "pn.toml"))
    S.save_config(patch={"part": {"clamp_length": 7.5}, "body": {"n_chambers": 5}})
    d = tomllib.loads((UP / "pn.toml").read_text(encoding="utf-8"))
    assert d["simulation"]["part"]["clamp_length"] == 7.5 and "part" not in d and d["body"]["n_chambers"] == 5


def test_cli_part_with_tendons():
    from softrobot_sim.cli_simulate import main
    p = _part('\n[[tendon]]\nhole = 1\nanchor = 40\n\n[[tendon]]\nhole = 2\n')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = main([str(p), "--steps", "2", "--quiet", "--segment", "2", "--direction", "180",
                   "--out", str(HOME / "res")])
    assert rc in (0, None), out.getvalue()[-2000:]
    assert (HOME / "res" / "report.md").is_file()
    # results.json: the machine-readable summary scripts and AI read (docs/DESIGN_FILES.md)
    import json
    r = json.loads((HOME / "res" / "results.json").read_text(encoding="utf-8"))
    assert r["three_d"] and r["segment"] == 2 and r["direction_deg"] == 180, r
    assert r["governing"] and r["max_usable_angle_deg"] > 0 and r["limits"]
    assert len(r["sweep"]) >= 2 and {"load", "angle_deg", "max_util", "self_contact"} <= set(r["sweep"][0])
    assert "Key numbers" in out.getvalue()


def test_markdown_help_pages():
    """The in-app help renders the docs' Markdown; heading ids must match GitHub's so links work."""
    from softrobot_sim import mdview
    html = mdview.render("# Hi\n\n## 2. Make a *robot*\n\n| a | b |\n|---|---|\n| `x|y` | [l](#hi) |\n\n"
                         "```\n<raw>\n```\n- one\n  - two\n", title="T")
    assert 'id="2-make-a-robot"' in html and "<table>" in html and "x|y" in html
    assert "&lt;raw&gt;" in html and html.count("<ul>") == 2 and 'href="#hi"' in html
    # every relative link and #anchor in the docs points at something that exists
    import re
    for doc in ["docs/TUTORIALS.md", "docs/USER_GUIDE.md", "docs/DESIGN_FILES.md", "examples/README.md", "README.md"]:
        f = ROOT / doc
        text = f.read_text(encoding="utf-8")
        ids = set(re.findall(r'\bid="([^"]+)"', mdview.render(text)))
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if target.startswith(("http", "mailto:")):
                continue
            path, _, anchor = target.partition("#")
            dest = (f.parent / path).resolve() if path else f
            assert dest.exists(), (doc, target)
            if anchor and dest.suffix == ".md":
                dids = ids if dest == f else set(re.findall(r'\bid="([^"]+)"',
                                                            mdview.render(dest.read_text(encoding="utf-8"))))
                assert anchor in dids, (doc, target)


def test_tip_stiffness_very_soft_robot():
    """A 1 mm notch ligament in TPU: a fixed 0.05 N probe curled the robot past its start (NaN,
    ~50 rod integrations). The scaled probe gives cantilever theory for the straight robot and
    needs only a handful of integrations, also for the bent robot."""
    import time
    from softrobot_sim.rod import probe_force
    from softrobot_sim.rod3d import fibers2d
    text = (ROOT / "designs" / "tdcr_notched_tpu95.toml").read_text(encoding="utf-8")
    text = text.replace("height = 8.0", "height = 6.0").replace("width = 8.0", "width = 6.0")
    text += tdn.blocks([dict(name="a", angle_deg=0.0, radius=2.5, max_force=6.0),
                        dict(name="b", angle_deg=180.0, radius=2.5, max_force=6.0)])
    p = HOME / "soft_notched.toml"
    p.write_text(text, encoding="utf-8")
    kind, m, _, _ = build(str(p), verbose=False)
    assert kind == "tdcr3d"
    calls = [0]
    orig = m.rod._integrate

    def counted(*a, **k):
        calls[0] += 1
        return orig(*a, **k)
    m.rod._integrate = counted
    L = m.rod.elements[-1].s1
    k_theory = probe_force(m.rod.elements, lambda el: fibers2d(el.section).EIy, frac=1.0, cap=1e9) / L
    k0 = m.tip_stiffness(0.0)
    assert abs(k0 / k_theory - 1) < 0.01, (k0, k_theory)
    assert calls[0] <= 10, calls[0]
    calls[0] = 0
    t = time.time()
    k3 = m.tip_stiffness(3.0)                              # curled by > 300 deg
    assert k3 > 0 and calls[0] <= 12 and time.time() - t < 30, (k3, calls[0])


def test_self_contact_exact_circle():
    """Uniform 8 mm robot, pure tip moment: an exact circle. Its ends are 2 R sin(theta/2) apart
    (R = L / theta): 8.99 mm at 330 deg (> 2 x 4 mm, free), 6.03 mm at 340 deg (touching).
    The same in 3-D (outer radius of the 8 x 8 mm square = 5.66 mm: touching from 323 deg)."""
    import math
    from scipy.optimize import brentq
    from softrobot_sim.analysis import self_contact
    from softrobot_sim.rod import LoadCase
    from softrobot_sim.rod3d import LoadCase3D
    text = (ROOT / "designs" / "tdcr_notched_tpu95.toml").read_text(encoding="utf-8")
    p = HOME / "uniform.toml"
    p.write_text(text.replace('layout = "notched"', 'layout = "uniform"'), encoding="utf-8")
    kind, m, _, _ = build(str(p), verbose=False)
    assert kind == "parametric_tdcr"

    hi = 4 * m.rod.elements[0].section.EI0 * math.radians(360) / 100      # 4 x the linear moment for 360 deg

    def at(deg):
        M = brentq(lambda M: m.rod.solve(LoadCase(tip_moment=M)).tip_angle_deg - deg, 0.0, hi, xtol=1e-6)
        return m.rod.solve(LoadCase(tip_moment=M))
    for deg, touching in ((330, False), (340, True)):
        sol = at(deg)
        th = math.radians(deg)
        gap = float(math.hypot(sol.x[-1] - sol.x[0], sol.y[-1] - sol.y[0]))
        Ld = 100 * (1 + float(sol.eps0.mean()))                              # extensible rod
        assert abs(gap - 2 * (Ld / th) * math.sin(th / 2)) < 0.05, (gap, Ld)  # it is a circle
        assert self_contact(m.rod, sol)[0] == touching, (deg, self_contact(m.rod, sol))
    from softrobot_sim.rod3d import Rod3D
    r3 = Rod3D.from_planar(m.rod)
    for deg, touching in ((318, False), (328, True)):
        M = brentq(lambda M: r3.solve(LoadCase3D(tip_moment=(0, 0, M))).tip_angle_deg - deg, 0.0, hi, xtol=1e-6)
        sol = r3.solve(LoadCase3D(tip_moment=(0, 0, M)))
        assert self_contact(r3, sol)[0] == touching, (deg, self_contact(r3, sol))


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:  # noqa
                failed += 1
                import traceback
                print(f"FAIL {name}: {type(e).__name__}: {e}")
                traceback.print_exc()
    print(f"\n{'all passed' if not failed else f'{failed} failed'}")
    sys.exit(1 if failed else 0)
