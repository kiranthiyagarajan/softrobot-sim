"""
Mesh / project readers: STL (ascii + binary), OBJ, 3MF (incl. Bambu Studio /
OrcaSlicer / PrusaSlicer projects with per-part extruder assignment and sliced
.gcode.3mf files), STEP (only if the optional `gmsh` package is installed).

All readers return a list of Body(vertices, faces, tool, name) in millimetres.
`tool` is the 0-based extruder index (multi-material assignment) when the file
carries one, else 0.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Body:
    vertices: np.ndarray   # (n, 3) float
    faces: np.ndarray      # (m, 3) int
    tool: int = 0
    name: str = ""


@dataclass
class ProjectFile:
    bodies: list
    gcode_text: str | None = None
    settings: dict = field(default_factory=dict)
    source: str = ""
    kind: str = "mesh"           # mesh | sliced
    warnings: list = field(default_factory=list)


# ======================================================================= STL
def read_stl(path) -> list:
    data = Path(path).read_bytes()
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if 84 + 50 * n == len(data):
            rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                                count=n, offset=84)
            tri = rec["v"].astype(float)
            return [_body_from_triangles(tri, name=Path(path).stem)]
    txt = data.decode(errors="replace")
    vs = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", txt)
    tri = np.array(vs, float).reshape(-1, 3, 3)
    return [_body_from_triangles(tri, name=Path(path).stem)]


def _body_from_triangles(tri, name="", tool=0):
    v = tri.reshape(-1, 3)
    key = np.round(v, 5)
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    return Body(uniq, inv.reshape(-1, 3), tool, name)


# ======================================================================= OBJ
def read_obj(path) -> list:
    verts, faces = [], []
    groups = []
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.startswith("v "):
            verts.append([float(t) for t in line.split()[1:4]])
        elif line.startswith("f "):
            idx = [int(t.split("/")[0]) for t in line.split()[1:]]
            idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
            for k in range(1, len(idx) - 1):
                faces.append([idx[0], idx[k], idx[k + 1]])
    return [Body(np.array(verts, float), np.array(faces, int), 0, Path(path).stem)]


# ======================================================================= 3MF
_NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
       "p": "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"}
_UNIT = {"micron": 1e-3, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def _tf(s):
    if not s:
        return np.eye(4)
    a = [float(t) for t in s.split()]
    M = np.eye(4)
    M[:3, :3] = np.array(a[:9]).reshape(3, 3)      # rows: m00 m01 m02 / m10.. / m20..
    M[3, :3] = a[9:12]
    return M  # row-vector convention: p' = [p 1] @ M


def _apply(M, V):
    return np.c_[V, np.ones(len(V))] @ M[:, :3]


def read_3mf(path) -> ProjectFile:
    z = zipfile.ZipFile(path)
    names = z.namelist()
    pf = ProjectFile(bodies=[], source=str(path))
    # ---------------- sliced project?
    gnames = sorted(n for n in names if n.lower().endswith(".gcode"))
    if gnames:
        pf.kind = "sliced"
        pf.gcode_text = z.read(gnames[0]).decode(errors="replace")
        if len(gnames) > 1:
            pf.warnings.append(f"{len(gnames)} plates sliced; using {gnames[0]}")
    for cfg in ("Metadata/project_settings.config",):
        if cfg in names:
            try:
                pf.settings = json.loads(z.read(cfg).decode(errors="replace"))
            except json.JSONDecodeError:
                pass
    if pf.gcode_text is not None:
        return pf          # sliced: the toolpaths are the part; the meshes in the file are not needed
    # ---------------- extruder assignment metadata
    obj_ex, part_ex, part_type = {}, {}, {}
    prusa_vol = {}
    if "Metadata/model_settings.config" in names:          # Bambu / Orca
        root = ET.fromstring(z.read("Metadata/model_settings.config"))
        for ob in root.iter("object"):
            oid = ob.get("id")
            for md in ob.findall("metadata"):
                if md.get("key") == "extruder":
                    obj_ex[oid] = int(md.get("value")) - 1
            for pt in ob.findall("part"):
                pid = pt.get("id")
                part_type[(oid, pid)] = pt.get("subtype", "normal_part")
                for md in pt.findall("metadata"):
                    if md.get("key") == "extruder":
                        part_ex[(oid, pid)] = int(md.get("value")) - 1
    if "Metadata/Slic3r_PE_model.config" in names:         # PrusaSlicer
        root = ET.fromstring(z.read("Metadata/Slic3r_PE_model.config"))
        for ob in root.iter("object"):
            oid = ob.get("id")
            for md in ob.findall("metadata"):
                if md.get("key") == "extruder":
                    obj_ex[oid] = int(md.get("value")) - 1
            vols = []
            for vol in ob.findall("volume"):
                ex = None; vt = "ModelPart"
                for md in vol.findall("metadata"):
                    if md.get("key") == "extruder":
                        ex = int(md.get("value")) - 1
                    if md.get("key") == "volume_type":
                        vt = md.get("value")
                vols.append((int(vol.get("firstid")), int(vol.get("lastid")), ex, vt))
            prusa_vol[oid] = vols

    # ---------------- geometry
    models = {}

    def load_model(name):
        name = name.lstrip("/")
        if name not in models:
            root = ET.fromstring(z.read(name))
            unit = _UNIT.get(root.get("unit", "millimeter"), 1.0)
            objs = {}
            for ob in root.iter(f"{{{_NS['m']}}}object"):
                objs[ob.get("id")] = ob
            models[name] = (root, objs, unit)
        return models[name]

    main = "3D/3dmodel.model"
    if main not in names:
        cand = [n for n in names if n.endswith(".model")]
        main = cand[0]
    root, objs, unit = load_model(main)

    def emit(model_name, oid, M, top_oid, tool):
        _, objs_, unit_ = load_model(model_name)
        ob = objs_[oid]
        mesh = ob.find("m:mesh", _NS)
        if mesh is not None:
            V = np.array([[float(v.get("x")), float(v.get("y")), float(v.get("z"))]
                          for v in mesh.find("m:vertices", _NS)], float) * unit_
            F = np.array([[int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))]
                          for t in mesh.find("m:triangles", _NS)], int)
            V = _apply(M, V)
            ptype = part_type.get((top_oid, oid), "normal_part")
            if ptype != "normal_part":
                pf.warnings.append(f"skipped {ptype} '{ob.get('name', oid)}'")
                return
            if top_oid in prusa_vol and prusa_vol[top_oid]:
                for (a, b, ex, vt) in prusa_vol[top_oid]:
                    if vt != "ModelPart":
                        pf.warnings.append(f"skipped Prusa {vt}")
                        continue
                    pf.bodies.append(Body(V, F[a:b + 1], ex if ex is not None else tool,
                                          ob.get("name", oid)))
            else:
                t = part_ex.get((top_oid, oid), tool)
                pf.bodies.append(Body(V, F, t, ob.get("name", oid)))
        comps = ob.find("m:components", _NS)
        if comps is not None:
            for c in comps:
                path_ = c.get(f"{{{_NS['p']}}}path") or model_name
                emit(path_, c.get("objectid"), _tf(c.get("transform")) @ M, top_oid, tool)

    build = root.find("m:build", _NS)
    for item in build:
        oid = item.get("objectid")
        emit(main, oid, _tf(item.get("transform")), oid, obj_ex.get(oid, 0))
    return pf


# ======================================================================= STEP (optional)
def read_step(path) -> list:
    try:
        import gmsh
    except ImportError as e:
        raise RuntimeError(
            "STEP needs the optional 'gmsh' package (pip install gmsh), or export STL/3MF from "
            "your CAD. Recommended: open the STEP in Bambu Studio / OrcaSlicer, slice it with "
            "your real settings and load the sliced .gcode.3mf here.") from e
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.importShapes(str(path))
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 0.5)
    gmsh.model.mesh.generate(2)
    nodes, coords, _ = gmsh.model.mesh.getNodes()
    V = coords.reshape(-1, 3)
    idx = {t: i for i, t in enumerate(nodes)}
    bodies = []
    for dim, tag in gmsh.model.getEntities(3) or [(3, -1)]:
        types, _, ntags = gmsh.model.mesh.getElements(2)
        for t, nt in zip(types, ntags):
            if t == 2:
                F = np.array([idx[n] for n in nt]).reshape(-1, 3)
                bodies.append(Body(V.copy(), F, 0, Path(path).stem))
        break
    gmsh.finalize()
    return bodies


def read_any(path) -> ProjectFile:
    p = Path(path)
    ext = "".join(p.suffixes[-2:]).lower() if p.name.lower().endswith(".gcode.3mf") else p.suffix.lower()
    if ext in (".3mf", ".gcode.3mf"):
        return read_3mf(p)
    if ext == ".stl":
        return ProjectFile(bodies=read_stl(p), source=str(p))
    if ext == ".obj":
        return ProjectFile(bodies=read_obj(p), source=str(p))
    if ext in (".step", ".stp"):
        return ProjectFile(bodies=read_step(p), source=str(p))
    if ext in (".gcode", ".gco", ".g"):
        return ProjectFile(bodies=[], gcode_text=p.read_text(errors="replace"), source=str(p), kind="sliced")
    if ext == ".bgcode":
        raise RuntimeError("Binary G-code (.bgcode) is compressed; in PrusaSlicer disable "
                           "'binary G-code' (Printer settings > General) and export plain .gcode.")
    raise RuntimeError(f"unsupported file type '{ext}'. Use .gcode.3mf / .3mf / .gcode / .stl / .obj "
                       f"(.step with gmsh installed)")


# ======================================================================= voxelise
def slice_mesh_fill(V, F, z, x0, y0, dx, nx, ny):
    """Even-odd scanline fill of the mesh cross-section at height z -> bool (nx, ny)."""
    tri = V[F]                                   # (m,3,3)
    zt = tri[:, :, 2] - z
    above_ = zt > 0
    cnt = above_.sum(axis=1)
    m = (cnt == 1) | (cnt == 2)
    if not m.any():
        return np.zeros((nx, ny), bool)
    tri, zt, above_ = tri[m], zt[m], above_[m]
    # the lone vertex (the one on the minority side)
    lone_above = above_.sum(axis=1) == 1
    lone = np.where(lone_above, np.argmax(above_, axis=1), np.argmin(above_, axis=1))
    i0 = lone
    i1 = (lone + 1) % 3
    i2 = (lone + 2) % 3
    r = np.arange(len(tri))
    P0, P1, P2 = tri[r, i0], tri[r, i1], tri[r, i2]
    z0, z1, z2 = zt[r, i0], zt[r, i1], zt[r, i2]
    ta = z0 / (z0 - z1)
    tb = z0 / (z0 - z2)
    A = P0 + (P1 - P0) * ta[:, None]
    B = P0 + (P2 - P0) * tb[:, None]
    # scanline along y rows (pixel centres), crossings in x
    yc = y0 + (np.arange(ny) + 0.5) * dx
    ay, by = A[:, 1], B[:, 1]
    lo, hi = np.minimum(ay, by), np.maximum(ay, by)
    j0 = np.ceil((lo - y0) / dx - 0.5).astype(int)
    j1 = np.ceil((hi - y0) / dx - 0.5).astype(int) - 1
    j0 = np.clip(j0, 0, ny); j1 = np.clip(j1, -1, ny - 1)
    n_rows = np.maximum(j1 - j0 + 1, 0)
    if n_rows.sum() == 0:
        return np.zeros((nx, ny), bool)
    seg_id = np.repeat(np.arange(len(A)), n_rows)
    offs = np.arange(n_rows.sum()) - np.repeat(np.cumsum(n_rows) - n_rows, n_rows)
    rows = j0[seg_id] + offs
    yr = yc[rows]
    t = (yr - ay[seg_id]) / (by[seg_id] - ay[seg_id])
    xr = A[seg_id, 0] + t * (B[seg_id, 0] - A[seg_id, 0])
    order = np.lexsort((xr, rows))
    rows, xr = rows[order], xr[order]
    # pair consecutive crossings within each row
    out = np.zeros((nx, ny), bool)
    diff = np.zeros((ny, nx + 1), int)
    start = np.r_[0, np.flatnonzero(np.diff(rows)) + 1]
    counts = np.diff(np.r_[start, len(rows)])
    rank = np.arange(len(rows)) - np.repeat(start, counts)
    is_open = rank % 2 == 0
    col = np.clip(np.ceil((xr - x0) / dx - 0.5).astype(int), 0, nx)
    np.add.at(diff, (rows[is_open], col[is_open]), 1)
    np.add.at(diff, (rows[~is_open], col[~is_open]), -1)
    inside = np.cumsum(diff, axis=1)[:, :nx] > 0
    out[:, :] = inside.T
    return out
