# 3D Beni assets

The 3D map view (`src/components/Beni3D.tsx`) loads these at runtime:

- `beni_mesh.json`: the body, head and leg meshes from the official [Open-Beni](https://github.com/Mondo-Robotics/Open-Beni)
  model, packed into one file in its Y-up world-posed frame, plus each wheel's centre and radius (the wheels
  are drawn procedurally).
- `beni_white.png`: the body texture, unchanged from Open-Beni.

Both come from Open-Beni by Mondo Robotics, released under the MIT License, which is included as
[`LICENSE-Open-Beni.txt`](LICENSE-Open-Beni.txt). The build copies `public/` into `dist/`, so they ship with the web
app, the Docker image and the Android app.

These files were made from Open-Beni commit `4545b86`. To rebuild them from an Open-Beni checkout (the
mesh output is byte-identical for that commit):

```
python3 scripts/beni/obj2json.py <open-beni>/assets/beni_base/meshes app/web/public/beni/beni_mesh.json
cp <open-beni>/assets/beni_base/textures/beni_white.png app/web/public/beni/
```

The real dimensions read off this model live in `app/gateway/beni/geometry.py` (one source of truth for the
planner, the 2D map footprint and this 3D view).
