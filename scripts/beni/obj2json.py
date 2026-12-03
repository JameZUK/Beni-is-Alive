#!/usr/bin/env python3
"""Pack Open-Beni's body OBJ meshes into one compact JSON for the web 3D view.

The OBJ vertices are all authored in a single Y-up world frame at a fixed standing pose, so loading them
together assembles a correct Beni. We emit NON-INDEXED position/normal/uv arrays per link (de-referencing the
OBJ's separate v/vt/vn indices), rounded to mm/4-dp, which the TS side drops straight into BufferGeometry.
Wheels (23k verts, 8 MB each) are left out — the TS renders them procedurally from each wheel mesh's centre and
radius (its bounding box), which are all this keeps of them. Y-up is kept; the component converts to Three.js
(also Y-up) directly.

Usage: obj2json.py <open-beni>/assets/beni_base/meshes app/web/public/beni/beni_mesh.json
"""
import json
import os
import sys

SRC = sys.argv[1]      # open-beni/assets/beni_base/meshes
OUT = sys.argv[2]      # app/web/public/beni/beni_mesh.json
LINKS = {
    "base": "VIS_base_link_00_BASE_VIS.obj",
    "head": "VIS_head_00_HEAD_VIS.obj",
    "L1": "VIS_L1_Link_00_L1_VIS.obj",
    "L2": "VIS_L2_Link_00_L1_VIS.obj",
    "R1": "VIS_R1_Link_00_R1_VIS.obj",
    "R2": "VIS_R2_Link_00_R2_VIS.obj",
}
WHEELS = {"LW": "VIS_LW_Link_00_LW_VIS.obj", "RW": "VIS_RW_Link_00_RW_VIS.obj"}


def load_obj(path):
    vs, vts, vns, faces = [], [], [], []
    for line in open(path):
        p = line.split()
        if not p:
            continue
        if p[0] == "v":
            vs.append([float(x) for x in p[1:4]])
        elif p[0] == "vt":
            vts.append([float(p[1]), float(p[2])])
        elif p[0] == "vn":
            vns.append([float(x) for x in p[1:4]])
        elif p[0] == "f":
            idx = []
            for tok in p[1:]:
                a = (tok.split("/") + ["", ""])[:3]
                vi = int(a[0]) - 1
                ti = int(a[1]) - 1 if a[1] else -1
                ni = int(a[2]) - 1 if a[2] else -1
                idx.append((vi, ti, ni))
            for i in range(1, len(idx) - 1):           # fan-triangulate
                faces.append((idx[0], idx[i], idx[i + 1]))
    pos, nor, uv = [], [], []
    for tri in faces:
        for vi, ti, ni in tri:
            pos += [round(c, 5) for c in vs[vi]]
            nor += [round(c, 5) for c in (vns[ni] if 0 <= ni < len(vns) else [0, 1, 0])]
            uv += [round(vts[ti][0], 5), round(vts[ti][1], 5)] if 0 <= ti < len(vts) else [0.0, 0.0]
    return {"pos": pos, "nor": nor, "uv": uv, "n": len(pos) // 3}


out = {"note": "Open-Beni MIT model, Y-up world-posed; non-indexed pos/nor/uv", "links": {}}
mins = [1e9, 1e9, 1e9]
maxs = [-1e9, -1e9, -1e9]
for name, fn in LINKS.items():
    m = load_obj(os.path.join(SRC, fn))
    out["links"][name] = m
    for i in range(0, len(m["pos"]), 3):
        for k in range(3):
            mins[k] = min(mins[k], m["pos"][i + k])
            maxs[k] = max(maxs[k], m["pos"][i + k])
out["bbox"] = {"min": [round(x, 4) for x in mins], "max": [round(x, 4) for x in maxs]}
out["wheels"] = {}
for name, fn in WHEELS.items():                 # centre and radius only: the axle runs along Z
    vs = [[float(x) for x in line.split()[1:4]] for line in open(os.path.join(SRC, fn)) if line.startswith("v ")]
    lo = [min(v[k] for v in vs) for k in range(3)]
    hi = [max(v[k] for v in vs) for k in range(3)]
    out["wheels"][name] = {"c": [round((lo[k] + hi[k]) / 2, 4) for k in range(3)],
                           "r": round(max(hi[0] - lo[0], hi[1] - lo[1]) / 2, 4)}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(out, open(OUT, "w"), separators=(",", ":"))
sz = os.path.getsize(OUT)
print("wrote %s (%d KB); bbox %s..%s; tris/link: %s" % (
    OUT, sz // 1024, out["bbox"]["min"], out["bbox"]["max"],
    {k: v["n"] // 3 for k, v in out["links"].items()}))
