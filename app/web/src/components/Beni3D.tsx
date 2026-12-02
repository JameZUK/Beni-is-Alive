// A real 3D Beni, built from the official Open-Beni model (MIT): the body/head/leg meshes are authored in one
// Y-up world-posed frame (so they assemble correctly), and the wheels are drawn procedurally from their real
// 38 mm radius. It doubles as a 3D map: the floor carries Beni's trail, remembered obstacles and the planned
// route, and Beni is posed live from telemetry (body heading, head direction, stand height). Three.js is loaded
// lazily so it never weighs on the rest of the app.
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import type { OdometryStatus } from '../api/types';

interface MeshJSON {
  links: Record<string, { pos: number[]; nor: number[]; uv: number[] }>;
  wheels: Record<string, { c: [number, number, number]; r: number }>;
  bbox: { min: number[]; max: number[] };
}

export interface Beni3DProps {
  odo: OdometryStatus | null;
  /** Body heading in degrees, + = turned right (gateway drive.heading); falls back to odometry heading. */
  headingDeg?: number | null;
  /** Head direction in degrees relative to the body, + = right (gateway drive.head_deg). */
  headDeg?: number | null;
  /** Stand height in metres (gateway drive.height_m); ~0.11 default. */
  heightM?: number | null;
  standing?: boolean;
  height?: number; // px
}

const OBST_COLOR: Record<string, number> = { seen: 0x8a93a6, brake: 0xffa94d, bump: 0xff6b6b };

export default function Beni3D({ odo, headingDeg, headDeg, heightM, standing = true, height = 340 }: Beni3DProps) {
  const host = useRef<HTMLDivElement>(null);
  const api = useRef<{
    beni: THREE.Group;
    head: THREE.Group;
    legs: THREE.Group;
    floor: THREE.Group;
    setPose: () => void;
    dispose: () => void;
  } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  // keep the latest props in a ref so the animation loop reads fresh values without re-creating the scene
  const live = useRef({ odo, headingDeg, headDeg, heightM, standing });
  live.current = { odo, headingDeg, headDeg, heightM, standing };

  useEffect(() => {
    let alive = true;
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    el.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    // soft studio reflections so the model's materials read as a real product, not flat shading
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    pmrem.dispose();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.05, 50);
    camera.position.set(0.55, 0.42, 0.62);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.target.set(0, 0.12, 0);
    controls.minDistance = 0.3;
    controls.maxDistance = 3;
    controls.maxPolarAngle = Math.PI / 2 + 0.05;

    // lighting — soft key + fill + rim for a clean product look
    scene.add(new THREE.HemisphereLight(0xffffff, 0x4a4f63, 0.85));
    const key = new THREE.DirectionalLight(0xffffff, 1.5);
    key.position.set(0.6, 1.1, 0.5);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.near = 0.1;
    key.shadow.camera.far = 3;
    (['left', 'right', 'top', 'bottom'] as const).forEach((k) => ((key.shadow.camera as unknown as Record<string, number>)[k] = k === 'left' || k === 'bottom' ? -0.6 : 0.6));
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x88aaff, 0.5);
    rim.position.set(-0.5, 0.4, -0.6);
    scene.add(rim);

    // floor: soft contact-shadow disc + faint grid (the map plane, y = 0)
    const floor = new THREE.Group();
    scene.add(floor);
    const disc = new THREE.Mesh(new THREE.CircleGeometry(1.4, 64), new THREE.ShadowMaterial({ opacity: 0.28 }));
    disc.rotation.x = -Math.PI / 2;
    disc.receiveShadow = true;
    floor.add(disc);
    const grid = new THREE.GridHelper(4, 40, 0x3a4152, 0x272c3a);
    (grid.material as THREE.Material).opacity = 0.35;
    (grid.material as THREE.Material).transparent = true;
    floor.add(grid);

    const beni = new THREE.Group();
    const legs = new THREE.Group(); // body + legs + wheels (everything that yaws with the body)
    const head = new THREE.Group(); // head mesh, yaws independently about the neck
    beni.add(legs);
    beni.add(head);
    scene.add(beni);

    const setPose = () => {
      const s = live.current;
      // The model's forward is +X; the map's "ahead" is +y → world +Z. Facing world = (sin h, 0, cos h) with
      // h the heading (+ = turned right, clockwise from above), and R_y(h − 90°)·(+X) gives exactly that.
      const h = THREE.MathUtils.degToRad(s.headingDeg ?? s.odo?.heading ?? 0);
      beni.rotation.y = h - Math.PI / 2;
      head.rotation.y = -THREE.MathUtils.degToRad(s.headDeg ?? 0); // relative to the body, clockwise = −Y
      // stand height: lift the whole robot a touch as it rises (0.08–0.15 m → 0..0.04 m lift), crouch when folded
      const hm = s.standing === false ? 0.06 : s.heightM ?? 0.111;
      beni.position.y = THREE.MathUtils.clamp((hm - 0.111) * 0.9, -0.05, 0.04);
    };
    api.current = { beni, head, legs, floor, setPose, dispose: () => {} };

    (async () => {
      try {
        const [meshRes, tex] = await Promise.all([
          fetch(`${import.meta.env.BASE_URL}beni/beni_mesh.json`).then((r) => {
            if (!r.ok) throw new Error(`model ${r.status}`);
            return r.json() as Promise<MeshJSON>;
          }),
          new THREE.TextureLoader().loadAsync(`${import.meta.env.BASE_URL}beni/beni_white.png`).catch(() => null),
        ]);
        if (!alive) return;
        if (tex) {
          tex.colorSpace = THREE.SRGBColorSpace;
          tex.flipY = false; // OBJ uv origin is bottom-left; our non-indexed uvs keep OBJ convention
        }
        const body = new THREE.MeshStandardMaterial({ map: tex ?? null, color: tex ? 0xffffff : 0xdfe3ea, metalness: 0.15, roughness: 0.62 });
        for (const [name, m] of Object.entries(meshRes.links)) {
          const g = new THREE.BufferGeometry();
          g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(m.pos), 3));
          g.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(m.nor), 3));
          g.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(m.uv), 2));
          const mesh = new THREE.Mesh(g, body);
          mesh.castShadow = true;
          (name === 'head' ? head : legs).add(mesh);
        }
        // Beni's clearance circle on the floor (the planner's enclosing radius, beni/geometry.py ROBOT_RADIUS)
        const rr = live.current.odo?.robot?.radius ?? 0.133;
        const ring = new THREE.Mesh(
          new THREE.RingGeometry(rr - 0.006, rr, 56),
          new THREE.MeshBasicMaterial({ color: 0x5aa0ff, transparent: true, opacity: 0.3, side: THREE.DoubleSide }),
        );
        ring.rotation.x = -Math.PI / 2;
        ring.position.y = 0.001;
        beni.add(ring);
        // pivot the head about its neck (horizontal centre) so a head-turn spins in place, not in an arc
        const headMesh = head.children[0] as THREE.Mesh | undefined;
        if (headMesh) {
          headMesh.geometry.computeBoundingBox();
          const bb = headMesh.geometry.boundingBox!;
          const cx = (bb.min.x + bb.max.x) / 2;
          const cz = (bb.min.z + bb.max.z) / 2;
          headMesh.geometry.translate(-cx, 0, -cz);
          head.position.set(cx, 0, cz);
        }
        // procedural wheels (dark rubber) at the real centres, axle along Z
        const tyre = new THREE.MeshStandardMaterial({ color: 0x23262e, metalness: 0.1, roughness: 0.8 });
        const hub = new THREE.MeshStandardMaterial({ color: 0x9aa2b1, metalness: 0.5, roughness: 0.4 });
        for (const w of Object.values(meshRes.wheels)) {
          const grp = new THREE.Group();
          const t = new THREE.Mesh(new THREE.CylinderGeometry(w.r, w.r, 0.021, 28), tyre);
          t.rotation.x = Math.PI / 2;
          t.castShadow = true;
          const hb = new THREE.Mesh(new THREE.CylinderGeometry(w.r * 0.45, w.r * 0.45, 0.023, 20), hub);
          hb.rotation.x = Math.PI / 2;
          grp.add(t, hb);
          grp.position.set(w.c[0], w.c[1], w.c[2]);
          legs.add(grp);
        }
        setPose();
        setReady(true);
      } catch (e) {
        if (alive) setErr((e as Error).message);
      }
    })();

    const ro = new ResizeObserver(() => {
      const w = el.clientWidth || 1;
      const h = el.clientHeight || 1;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    });
    ro.observe(el);

    let raf = 0;
    const loop = () => {
      raf = requestAnimationFrame(loop);
      setPose();
      controls.update();
      renderer.render(scene, camera);
    };
    loop();

    return () => {
      alive = false;
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      scene.traverse((o) => {
        const mesh = o as THREE.Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
      });
      el.removeChild(renderer.domElement);
      api.current = null;
    };
  }, []);

  // rebuild the map layers (obstacles/trail/route) when the odometry changes
  useEffect(() => {
    const a = api.current;
    if (!a || !ready) return;
    const floor = a.floor;
    // clear previous map layers (keep disc[0] + grid[1])
    while (floor.children.length > 2) {
      const c = floor.children.pop()!;
      ((c as THREE.Mesh).geometry as THREE.BufferGeometry | undefined)?.dispose();
    }
    if (!odo) return;
    const toWorld = (x: number, y: number): [number, number] => [x, y]; // map x→world x, map y→world z
    // obstacles as small floor tiles
    const obst = odo.obstacles ?? [];
    if (obst.length) {
      for (const [x, y, src] of obst) {
        const [wx, wz] = toWorld(x, y);
        const tile = new THREE.Mesh(
          new THREE.CircleGeometry(0.05, 10),
          new THREE.MeshBasicMaterial({ color: OBST_COLOR[src] ?? 0x8a93a6, transparent: true, opacity: 0.55 }),
        );
        tile.rotation.x = -Math.PI / 2;
        tile.position.set(wx, 0.002, wz);
        floor.add(tile);
      }
    }
    // trail as a line
    if (odo.trail && odo.trail.length > 1) {
      const pts = odo.trail.map(([x, y]) => new THREE.Vector3(x, 0.004, y));
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: 0x5aa0ff, transparent: true, opacity: 0.6 }));
      floor.add(line);
    }
    // planned route (nav) as a bright line + goal marker
    const route = odo.nav?.route;
    if (route && route.length) {
      const pts = [new THREE.Vector3(odo.x, 0.006, odo.y), ...route.map(([x, y]) => new THREE.Vector3(x, 0.006, y))];
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: 0x51d98a }));
      floor.add(line);
      const g = odo.nav?.goal;
      if (g) {
        const goal = new THREE.Mesh(new THREE.RingGeometry(0.04, 0.06, 20), new THREE.MeshBasicMaterial({ color: 0x51d98a, side: THREE.DoubleSide }));
        goal.rotation.x = -Math.PI / 2;
        goal.position.set(g[0], 0.006, g[1]);
        floor.add(goal);
      }
    }
    // the floor follows Beni so Beni stays centred: offset the floor by −pose
    floor.position.set(-odo.x, 0, -odo.y);
  }, [odo, ready]);

  return (
    <div className="beni3d" style={{ height }}>
      <div ref={host} className="beni3d-canvas" />
      {!ready && !err && <div className="beni3d-overlay small dim">Loading 3D Beni…</div>}
      {err && <div className="beni3d-overlay small warn">3D view unavailable: {err}</div>}
    </div>
  );
}
