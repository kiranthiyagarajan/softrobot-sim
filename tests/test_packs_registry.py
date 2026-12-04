"""
Tests for the robot-type / process registry and material packs.

    python tests/test_packs_registry.py        (or: python -m pytest tests)

Runs in a throwaway workspace (SOFTROBOT_SIM_HOME), so installed packs and calibrations are untouched.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import sys
import tempfile
import threading
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(tempfile.mkdtemp(prefix="srs_test_"))
os.environ["SOFTROBOT_SIM_HOME"] = str(HOME)
os.environ["SOFTROBOT_SIM_NO_UPDATE_CHECK"] = "1"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from softrobot_sim import materials, packs, registry  # noqa: E402
from softrobot_sim.loader import build  # noqa: E402

EXAMPLE = ROOT / "examples" / "packs" / "silicone_casting_example.toml"


def _clean():
    for f in packs.pack_dir().glob("*.toml") if packs.pack_dir().is_dir() else []:
        f.unlink()
    materials.USER_LIB_FILE.unlink(missing_ok=True)


def _errors(text):
    import tomllib
    return packs.check(tomllib.loads(text))["errors"]


def _design(name, **changes):
    text = (ROOT / "designs" / name).read_text(encoding="utf-8")
    for a, b in changes.get("replace", []):
        assert a in text, a
        text = text.replace(a, b, 1)
    if changes.get("process"):
        text = f'process = "{changes["process"]}"\n' + text
    f = HOME / f"t_{name}"
    f.write_text(text, encoding="utf-8")
    return f


# ---------------------------------------------------------------- registry
def test_registry_types_and_errors():
    keys = {r.key for r in registry.robot_types()}
    assert {"tdcr", "tdcr3d", "pneumatic"} <= keys
    assert "tdcr3d" not in registry.part_types() and "pneumatic" in registry.part_types()
    assert registry.robot_type("TDCR").load_unit == "N"
    assert registry.robot_type("pneumatic").load_sign == -1.0
    for bad, fn in (("crawler", registry.robot_type), ("laser", registry.process)):
        try:
            fn(bad)
            raise AssertionError("no error")
        except ValueError as e:
            assert bad in str(e) and "known" in str(e)
    assert registry.process(None).key == "fdm"


def test_designs_dispatch_through_registry():
    expect = {"tdcr_notched_tpu95.toml": "parametric_tdcr", "tdcr_disks_tpu85_pla.toml": "parametric_tdcr",
              "tdcr3d_two_segment.toml": "tdcr3d", "pneunet_tpu85_pla.toml": "part"}
    for f, kind in expect.items():
        k, model, study, cfg = build(ROOT / "designs" / f, verbose=False)
        assert k == kind, (f, k)


def test_process_changes_materials():
    fdm = build(_design("tdcr_notched_tpu95.toml"), verbose=False)[1]
    cast = build(_design("tdcr_notched_tpu95.toml", process="cast"), verbose=False)[1]
    assert fdm.mat.kz_strength < 1.0 and cast.mat.kz_strength == 1.0 and cast.mat.layer_Kt == 1.0
    assert cast.mat.initial_modulus() == fdm.mat.initial_modulus()        # stiffness unchanged
    assert materials.get_material("TPU_95A").kz_strength == fdm.mat.kz_strength   # library untouched
    try:
        build(_design("tdcr_notched_tpu95.toml", process="laser"), verbose=False)
        raise AssertionError("unknown process accepted")
    except ValueError as e:
        assert "laser" in str(e)


# ---------------------------------------------------------------- packs
def test_install_use_export_remove():
    _clean()
    rep = packs.install(EXAMPLE.read_bytes(), EXAMPLE.name)
    assert rep["materials"] == ["Ecoflex_00-30", "Dragon_Skin_10"] and not rep["warnings"], rep
    m = materials.get_material("Ecoflex_00-30")
    assert m.pack == "Example: cast silicones" and abs(m.initial_modulus() - 0.09) < 1e-6
    f = _design("pneunet_tpu85_pla.toml", process="cast",
                replace=[('material = "TPU_85A"', 'material = "Ecoflex_00-30"'), ('material = "PLA"', 'material = "none"')])
    k, pm, st, cfg = build(f, verbose=False)
    assert pm.process.key == "cast" and all(t.kz_strength == 1.0 for t in pm.tool_mat.values())
    sw = st.sweep(max_load=5, steps=3, verbose=False)
    assert len(sw.steps) >= 2 and sw.angles[-1] > 0
    # same name again = update, not a second copy
    rep2 = packs.install(EXAMPLE.read_bytes(), "again.toml")
    assert rep2["replaced"] and len(packs.installed()) == 1
    # export -> remove -> import gives the same material
    text = packs.export(["Ecoflex_00-30", "Dragon_Skin_10"], "Round trip", "d", "me")
    packs.remove("Example: cast silicones")
    assert "Ecoflex_00-30" not in materials.load_library()[0]
    packs.install(text)
    m2 = materials.get_material("Ecoflex_00-30")
    for k in ("E0", "E_inf", "eps_soft", "uts", "elong_break", "tear_energy", "density"):
        assert getattr(m2, k) == getattr(m, k), k
    _clean()


def test_crlf_pack_loads():
    """A pack with Windows line endings (git checkout on Windows) must install and load."""
    _clean()
    raw = EXAMPLE.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    packs.install(raw, "crlf.toml")
    assert not any(p.get("error") for p in packs.installed()), packs.installed()
    assert materials.get_material("Dragon_Skin_10").pack
    _clean()


def test_layering_and_based_on():
    _clean()
    packs.install('''[pack]
name = "Layers"
[material."B@lab"]
based_on = "A@lab"
modulus_scale = 0.5
[material."A@lab"]
based_on = "TPU_92A"
uts = 30.0
[material."PLA@lab"]
based_on = "PLA"
E = 2500.0
''')
    lib = materials.load_library()[0]
    assert lib["B@lab"].modulus_scale == 0.5 and lib["B@lab"].uts == 30.0     # chain defined out of order
    assert lib["A@lab"].shore == "92A" and lib["PLA@lab"].E == 2500.0
    # your calibration with the same name wins over the pack
    materials.USER_LIB_FILE.parent.mkdir(parents=True, exist_ok=True)
    materials.USER_LIB_FILE.write_text('[material."A@lab"]\nbased_on = "TPU_95A"\nuts = 11.0\n', encoding="utf-8")
    assert materials.get_material("A@lab").uts == 11.0 and materials.get_material("A@lab").pack == ""
    _clean()


def test_validation_errors_and_warnings():
    _clean()
    ok = '[pack]\nname = "x"\n[material.M]\nbased_on = "TPU_95A"\n'
    assert not _errors(ok)
    cases = {
        "no name": '[material.M]\nbased_on = "TPU_95A"\n',
        "empty": '[pack]\nname = "x"\n',
        "newer format": '[pack]\nname = "x"\nformat = 9\n[material.M]\nbased_on = "TPU_95A"\n',
        "text for number": '[pack]\nname = "x"\n[material.M]\nuts = "strong"\n',
        "bool for number": '[pack]\nname = "x"\n[material.M]\nuts = true\n',
        "bad model": '[pack]\nname = "x"\n[material.M]\nmodel = "plasma"\n',
        "unknown parent": '[pack]\nname = "x"\n[material.M]\nbased_on = "Unobtainium"\n',
        "loop": '[pack]\nname = "x"\n[material.A]\nbased_on = "B"\n[material.B]\nbased_on = "A"\n',
        "curve half": '[pack]\nname = "x"\n[material.M]\ncurve_strain = [0.0, 0.1]\n',
        "curve order": '[pack]\nname = "x"\n[material.M]\ncurve_strain = [0.0, 0.2, 0.1]\ncurve_stress = [0, 1, 2]\n',
        "negative uts": '[pack]\nname = "x"\n[material.M]\nbased_on = "TPU_95A"\nuts = -1.0\n',
        "zero modulus": '[pack]\nname = "x"\n[material.M]\nE0 = 0.0\nE_inf = 0.0\n',
        "bad interface": '[pack]\nname = "x"\n[interface.TPUPLA]\nbond_strength = 2.0\n',
        "interface strength": '[pack]\nname = "x"\n[interface."TPU-PLA"]\nKt = 0.5\n',
        "builtin process": '[pack]\nname = "x"\n[process.fdm]\nlabel = "mine"\n',
        "process field": '[pack]\nname = "x"\n[process.sla]\nset = { colour = 1.0 }\n',
        "process scale": '[pack]\nname = "x"\n[process.sla]\nscale = { kz_strength = -1.0 }\n',
        "bad material name": '[pack]\nname = "x"\n[material."a\\"b"]\nbased_on = "TPU_95A"\n',
        "bad pack name": '[pack]\nname = "a\\nb"\n[material.M]\nbased_on = "TPU_95A"\n',
    }
    for what, text in cases.items():
        assert _errors(text), f"accepted: {what}"
    import tomllib
    rep = packs.check(tomllib.loads('[pack]\nname = "x"\ncolour = "red"\n[extra]\n[material."TPU_95A"]\n'
                                    'based_on = "TPU_95A"\nsparkle = 3\nkz_strength = 1.4\n'))
    w = " ".join(rep["warnings"])
    assert not rep["errors"] and "colour" in w and "[extra]" in w and "sparkle" in w and "replaces the built-in" in w
    # files that are not packs
    for raw, msg in ((b"\xff\xfe\x00bin", "text"), (b"[pack\nname=", "TOML"), (b"#" * (packs.MAX_BYTES + 1), "larger")):
        try:
            packs.install(raw, "f.toml")
            raise AssertionError("accepted junk")
        except ValueError as e:
            assert msg in str(e), (msg, str(e))
    assert not packs.installed()


def test_pack_process():
    _clean()
    packs.install('[pack]\nname = "SLA"\n[process.sla]\nlabel = "Resin printing"\nlayered = true\n'
                  'set = { layer_Kt = 1.05 }\nscale = { kz_strength = 1.2 }\n')
    p = registry.process("sla")
    assert p.source == "SLA" and p.label == "Resin printing"
    base = materials.get_material("TPU_95A")
    m = p.apply(base)
    assert m.layer_Kt == 1.05 and abs(m.kz_strength - 1.2 * base.kz_strength) < 1e-12
    text = packs.export([], "SLA copy", process_keys=["sla"])
    assert "[process.sla]" in text and "layer_Kt" in text
    _clean()
    try:
        registry.process("sla")
        raise AssertionError("process stayed after removing its pack")
    except ValueError:
        pass


def test_broken_pack_does_not_break_the_app():
    _clean()
    packs.pack_dir().mkdir(parents=True, exist_ok=True)
    (packs.pack_dir() / "broken.toml").write_text("[pack\n", encoding="utf-8")
    assert materials.get_material("TPU_95A")                 # library still loads
    inst = packs.installed()
    assert len(inst) == 1 and "error" in inst[0]
    assert [p.key for p in registry.processes()][:2] == ["fdm", "cast"]
    packs.remove("broken")
    assert not packs.installed()


def test_cli():
    from softrobot_sim.cli_packs import main
    _clean()
    out = HOME / "cli_export.toml"
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert main(["check", str(EXAMPLE)]) == 0
        assert main(["import", str(EXAMPLE)]) == 0
        assert main(["list"]) == 0
        assert main(["types"]) == 0
        assert main(["export", "-o", str(out), "--name", "CLI", "Dragon_Skin_10"]) == 0
        assert main(["remove", "Example: cast silicones"]) == 0
        assert main(["remove", "nothing"]) == 1
        bad = HOME / "bad.toml"
        bad.write_text('[pack]\nname = "bad"\n[material.M]\nuts = "x"\n', encoding="utf-8")
        assert main(["import", str(bad)]) == 1
    text = buf.getvalue()
    assert "Ecoflex_00-30" in text and "cast" in text and "ERROR" in text
    assert out.is_file() and "Dragon_Skin_10" in out.read_text(encoding="utf-8")
    _clean()


def test_server_endpoints():
    _clean()
    from softrobot_sim import webapp
    srv = webapp.Server(("127.0.0.1", 0), webapp.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def req(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = json.loads(r.read() or b"{}")
        c.close()
        return r.status, data

    try:
        st, t = req("GET", "/api/types")
        assert st == 200 and "pneumatic" in t["part_types"] and {p["key"] for p in t["processes"]} >= {"fdm", "cast"}
        st, r = req("POST", "/api/packs/import", EXAMPLE.read_bytes(), {"X-Filename": "s.toml"})
        assert st == 200 and r["ok"], r
        st, r = req("POST", "/api/packs/import", b'[pack]\nname = "bad"\n[material.M]\nuts = "x"\n',
                    {"X-Filename": "bad.toml"})
        assert st == 400 and not r["ok"] and r["errors"]
        st, m = req("GET", "/api/materials")
        assert any(x["name"] == "Ecoflex_00-30" and x["pack"] for x in m["materials"]) and len(m["packs"]) == 1
        st, r = req("POST", "/api/packs/export", json.dumps({"name": "Srv", "materials": ["Ecoflex_00-30"]}))
        assert st == 200 and r["path"].startswith("results/packs/") and Path(r["file"]).is_file()
        st, r = req("POST", "/api/packs/import_path", json.dumps({"path": "../../../../Windows/win.ini"}))
        assert st == 400 or "error" in r
        st, r = req("POST", "/api/packs/import_path", json.dumps({"path": "examples/packs/silicone_casting_example.toml"}))
        assert st == 200 and r["ok"] and r["replaced"]
        st, r = req("POST", "/api/packs/remove", json.dumps({"name": "Example: cast silicones"}))
        assert st == 200 and r["removed"]
    finally:
        srv.shutdown()
    _clean()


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
