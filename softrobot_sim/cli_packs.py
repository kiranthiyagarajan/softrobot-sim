"""
Material packs from the command line (the app has the same under File > Material packs).

    python -m softrobot_sim packs list
    python -m softrobot_sim packs import lab_tpu.toml [more.toml ...]
    python -m softrobot_sim packs check lab_tpu.toml          # check only, install nothing
    python -m softrobot_sim packs export -o lab_tpu.toml --name "Lab TPU" TPU_95A@x1c TPU_85A@x1c
    python -m softrobot_sim packs remove "Lab TPU"
    python -m softrobot_sim packs types                       # robot types and manufacturing processes
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path


def _report(rep, verb):
    for k, title in (("materials", "materials"), ("interfaces", "bonds"), ("processes", "processes")):
        if rep.get(k):
            print(f"  {title}: {', '.join(rep[k])}")
    for w in rep.get("warnings", []):
        print(f"  note: {w}")
    for e in rep.get("errors", []):
        print(f"  ERROR: {e}")
    if not rep.get("errors"):
        print(f"  {verb}")


def main(argv=None):
    from softrobot_sim import packs, registry, paths
    ap = argparse.ArgumentParser(prog="softrobot_sim packs", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="installed packs")
    p_imp = sub.add_parser("import", help="check and install pack files")
    p_imp.add_argument("files", nargs="+")
    p_chk = sub.add_parser("check", help="check pack files without installing them")
    p_chk.add_argument("files", nargs="+")
    p_exp = sub.add_parser("export", help="write materials (and pack processes) to a pack file")
    p_exp.add_argument("materials", nargs="*")
    p_exp.add_argument("-o", "--out", required=True, help="file to write")
    p_exp.add_argument("--name", required=True, help="pack name shown in the app")
    p_exp.add_argument("--description", default="")
    p_exp.add_argument("--author", default="")
    p_exp.add_argument("--version", default="1")
    p_exp.add_argument("--process", action="append", default=[], help="a pack-defined process to include")
    p_rm = sub.add_parser("remove", help="uninstall a pack (by name or file name)")
    p_rm.add_argument("name")
    sub.add_parser("types", help="robot types and manufacturing processes")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "list":
            inst = packs.installed()
            print(f"Material packs in {packs.pack_dir()}:" if inst else "No material packs installed.")
            for p in inst:
                print(f"- {p['name']}" + (f" v{p['version']}" if p.get("version") else "") + f"  ({p['file']})")
                if p.get("error"):
                    print(f"    cannot be read: {p['error']}")
                for k in ("materials", "interfaces", "processes"):
                    if p.get(k):
                        print(f"    {k}: {', '.join(p[k])}")
        elif a.cmd in ("import", "check"):
            bad = 0
            for f in a.files:
                print(f"{f}:")
                raw = Path(f).read_bytes()
                if a.cmd == "check":
                    try:
                        rep = packs.check(tomllib.loads(raw.decode("utf-8-sig")))
                    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
                        rep = {"errors": [f"not a valid TOML text file ({e})"]}
                    _report(rep, "OK, can be installed")
                else:
                    try:
                        rep = packs.install(raw, Path(f).name)
                        _report(rep, f"{'updated' if rep['replaced'] else 'installed'} as {rep['file']}")
                    except packs.PackError as e:
                        rep = e.report
                        _report(rep, "")
                    except ValueError as e:
                        rep = {"errors": [str(e)]}
                        _report(rep, "")
                bad += bool(rep.get("errors"))
            return 1 if bad else 0
        elif a.cmd == "export":
            text = packs.export(a.materials, a.name, a.description, a.author, a.version, a.process)
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"Wrote {a.out}")
        elif a.cmd == "remove":
            r = packs.remove(a.name)
            print(f"Removed {r['removed']} ({r['file']})")
        elif a.cmd == "types":
            print("Robot types (type = ...):")
            for r in registry.robot_types():
                src = ", ".join(x for x, ok in (("design file", r.from_design), ("sliced file / mesh", r.part_pipeline)) if ok)
                print(f"  {r.key:<10s} {r.label}; load: {r.actuation} [{r.load_unit}]; from: {src}")
            print("Manufacturing processes (process = ...):")
            for p in registry.processes():
                print(f"  {p.key:<10s} {p.label}" + ("" if p.source == "built-in" else f"  (pack: {p.source})"))
            print(f"(workspace: {paths.WORK})")
    except (ValueError, KeyError, OSError) as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
