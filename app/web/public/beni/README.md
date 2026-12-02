# 3D Beni assets

These are the assets the 3D map view (`src/components/Beni3D.tsx`) loads at runtime:

- `beni_mesh.json` — the body/head/leg meshes packed from the official **Open-Beni** model
  (MIT, github.com/Mondo-Robotics/Open-Beni), authored in one Y-up world-posed frame.
- `beni_white.png` — the body texture, copied from the same repo.

The binaries are **git-ignored** (they are vendor model files); they ship in the deploy because the build copies
`public/` into `dist/`. Regenerate the mesh JSON from a local Open-Beni checkout with:

```
python3 ../../scripts/beni/obj2json.py <open-beni>/assets/beni_base/meshes app/web/public/beni/beni_mesh.json
```

and copy the body texture (`beni_white.png`) from the same checkout.

The real dimensions read off this model live in `app/gateway/beni/geometry.py` (one source of truth for the
planner, the 2D map footprint and this 3D view).
