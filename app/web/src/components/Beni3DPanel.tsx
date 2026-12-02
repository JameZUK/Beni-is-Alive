// Live 3D Beni panel: polls the map (/api/places) and drive status (/api/drive) and feeds the real 3D model.
// Doubles as a 3D map — Beni on the floor with its trail, obstacles and planned route, posed live.
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { DriveStatus, OdometryStatus } from '../api/types';

const Beni3D = lazy(() => import('./Beni3D'));

export function Beni3DPanel({ height = 360 }: { height?: number }) {
  const [odo, setOdo] = useState<OdometryStatus | null>(null);
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const last = useRef<OdometryStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const [o, d] = await Promise.all([
          api.places(last.current?.obstacles ? last.current.obstacles_rev : undefined),
          api.drive().catch(() => null),
        ]);
        if (o.obstacles_unchanged && last.current) o.obstacles = last.current.obstacles;
        last.current = o;
        if (alive) {
          setOdo(o);
          if (d) setDrive(d);
        }
      } catch {
        /* keep the last frame */
      }
    };
    void tick();
    const id = setInterval(() => void tick(), 700);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);

  const nObst = odo?.obstacles?.length ?? 0;
  const src = odo?.tracking?.source;
  return (
    <div className="stack-sm">
      <Suspense fallback={<div className="beni3d" style={{ height }}><div className="beni3d-overlay small dim">Loading 3D Beni…</div></div>}>
        <Beni3D odo={odo} headingDeg={drive?.heading} headDeg={drive?.head_deg} heightM={drive?.height_m} standing={drive?.robot_state === 3} height={height} />
      </Suspense>
      <div className="beni3d-legend small dim">
        <span>Drag to orbit · scroll to zoom</span>
        <span className="beni3d-stats">
          {odo ? `${odo.distance.toFixed(1)} m driven` : '—'}
          {nObst ? ` · ${nObst} obstacle${nObst === 1 ? '' : 's'}` : ''}
          {odo?.nav?.active ? ` · ${odo.nav.phase ?? 'driving'}` : ''}
          {src ? ` · ${src === 'camera' ? 'camera tracking' : 'wheel odometry'}` : ''}
        </span>
      </div>
    </div>
  );
}
