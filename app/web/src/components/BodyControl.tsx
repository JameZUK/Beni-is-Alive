// Move Beni with your body: the phone/laptop camera watches you (MediaPipe pose), and your raised hand becomes
// a joystick — hand up = forward, down = back, left/right = turn, arm down = stop. It feeds the SAME safety-gated
// drive path as the sticks (driveSession.setAxes), so arming, the dead-man and the speed cap all still apply.
// MediaPipe (WASM + model) is loaded lazily from a CDN; Beni only moves while you're armed and the toggle is on.
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { PoseLandmarker } from '@mediapipe/tasks-vision';
import { driveSession, useDriveSession } from '../lib/driveSession';

const WASM_URL = 'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm';
const MODEL_URL = 'https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task';
const DEADZONE = 0.12; // ignore small hand movements near centre
const SMOOTH = 0.35; // low-pass on the control, so Beni doesn't jerk

// pose landmark indices
const L = { rShoulder: 12, lShoulder: 11, rWrist: 16, lWrist: 15, rHip: 24, lHip: 23 };

interface Control {
  forward: number;
  turn: number;
  active: boolean; // a hand is raised (driving); false = arm down = stop
}

/** Derive a joystick from the pose: the right wrist relative to the shoulders/hips. */
function controlFromPose(lm: { x: number; y: number }[]): Control {
  const rs = lm[L.rShoulder];
  const ls = lm[L.lShoulder];
  const rw = lm[L.rWrist];
  const rh = lm[L.rHip];
  if (!rs || !ls || !rw || !rh) return { forward: 0, turn: 0, active: false };
  const shoulderCx = (rs.x + ls.x) / 2;
  const shoulderY = (rs.y + ls.y) / 2;
  const torsoH = Math.max(0.12, rh.y - shoulderY); // shoulders to hips, normalised
  const halfW = Math.max(0.08, Math.abs(rs.x - ls.x) / 2);
  const active = rw.y < rh.y - 0.02; // wrist above the hip = hand raised = driving
  // image coords: y grows downward, so (shoulderY - wristY) > 0 means the hand is above the shoulders.
  let forward = (shoulderY - rw.y) / torsoH; // +1 ≈ hand a torso above the shoulders
  let turn = (rw.x - shoulderCx) / (halfW * 1.6); // + = hand to the image-right
  forward = Math.max(-1, Math.min(1, forward));
  turn = Math.max(-1, Math.min(1, turn));
  const dz = (v: number) => (Math.abs(v) < DEADZONE ? 0 : (v - Math.sign(v) * DEADZONE) / (1 - DEADZONE));
  return active ? { forward: dz(forward), turn: dz(turn), active } : { forward: 0, turn: 0, active: false };
}

function BodyControlInner() {
  const { status } = useDriveSession();
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [driving, setDriving] = useState(false);
  const [ctrl, setCtrl] = useState<Control>({ forward: 0, turn: 0, active: false });
  const drivingRef = useRef(false);
  drivingRef.current = driving;
  const mirrored = true; // selfie view: flip horizontally, and flip turn so it feels natural

  useEffect(() => {
    let landmarker: PoseLandmarker | null = null;
    let raf = 0;
    let stream: MediaStream | null = null;
    const smooth = { forward: 0, turn: 0 };
    let alive = true;

    (async () => {
      try {
        const { FilesetResolver, PoseLandmarker } = await import('@mediapipe/tasks-vision');
        const fileset = await FilesetResolver.forVisionTasks(WASM_URL);
        landmarker = await PoseLandmarker.createFromOptions(fileset, {
          baseOptions: { modelAssetPath: MODEL_URL, delegate: 'GPU' },
          runningMode: 'VIDEO',
          numPoses: 1,
        });
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false });
        if (!alive) return;
        const v = videoRef.current!;
        v.srcObject = stream;
        await v.play();
        setReady(true);
        const loop = () => {
          raf = requestAnimationFrame(loop);
          const vid = videoRef.current;
          const cv = canvasRef.current;
          if (!vid || !cv || !landmarker || vid.readyState < 2) return;
          cv.width = vid.videoWidth;
          cv.height = vid.videoHeight;
          const res = landmarker.detectForVideo(vid, performance.now());
          const g = cv.getContext('2d')!;
          g.clearRect(0, 0, cv.width, cv.height);
          const pose = res.landmarks?.[0];
          if (pose) {
            drawPose(g, pose, cv.width, cv.height, mirrored);
            const raw = controlFromPose(pose);
            const turn = mirrored ? -raw.turn : raw.turn;
            smooth.forward += (raw.forward - smooth.forward) * SMOOTH;
            smooth.turn += (turn - smooth.turn) * SMOOTH;
            const out: Control = { forward: raw.active ? +smooth.forward.toFixed(2) : 0, turn: raw.active ? +smooth.turn.toFixed(2) : 0, active: raw.active };
            setCtrl(out);
            if (drivingRef.current && driveSession.standing && driveSession.mine) {
              driveSession.setAxes({ forward: out.forward, turn: out.turn });
            }
          } else {
            setCtrl({ forward: 0, turn: 0, active: false });
            if (drivingRef.current) driveSession.setAxes({ forward: 0, turn: 0 });
          }
        };
        loop();
      } catch (e) {
        if (alive) setErr((e as Error).message || 'camera / model failed');
      }
    })();

    return () => {
      alive = false;
      cancelAnimationFrame(raf);
      driveSession.setAxes({ forward: 0, turn: 0 }); // never leave Beni with a held command
      landmarker?.close();
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  // stop sending the moment "drive" is turned off
  useEffect(() => {
    if (!driving) driveSession.setAxes({ forward: 0, turn: 0 });
  }, [driving]);

  const armed = status?.state === 'armed' && !!driveSession.mine;
  return (
    <div className="stack-sm">
      <div className="bodyctl" style={{ transform: mirrored ? 'scaleX(-1)' : undefined }}>
        <video ref={videoRef} className="bodyctl-video" playsInline muted />
        <canvas ref={canvasRef} className="bodyctl-canvas" />
        {!ready && !err && <div className="bodyctl-overlay small dim">Starting the camera…</div>}
        {err && <div className="bodyctl-overlay small warn">{err}</div>}
      </div>
      <div className="row between wrap" style={{ gap: 8 }}>
        <span className="small dim">
          Raise a hand to drive: up = forward, down = back, left/right = turn. Arm down = stop.
        </span>
        <span className="small mono" style={{ fontVariantNumeric: 'tabular-nums' }}>
          {ctrl.active ? `fwd ${ctrl.forward.toFixed(2)} · turn ${ctrl.turn.toFixed(2)}` : 'stopped'}
        </span>
      </div>
      <button
        type="button"
        className={`btn ${driving ? 'danger solid' : 'primary'} block`}
        disabled={!armed}
        onClick={() => setDriving((d) => !d)}
      >
        {driving ? 'Stop driving with my body' : armed ? 'Drive Beni with my body' : 'Stand Beni up first (Drive tab) to use this'}
      </button>
    </div>
  );
}

function drawPose(g: CanvasRenderingContext2D, lm: { x: number; y: number }[], w: number, h: number, _mirror: boolean) {
  const edges = [[11, 12], [11, 23], [12, 24], [23, 24], [12, 14], [14, 16], [11, 13], [13, 15]];
  g.lineWidth = 3;
  g.strokeStyle = 'rgba(90,160,255,0.85)';
  for (const [a, b] of edges) {
    const p = lm[a];
    const q = lm[b];
    if (!p || !q) continue;
    g.beginPath();
    g.moveTo(p.x * w, p.y * h);
    g.lineTo(q.x * w, q.y * h);
    g.stroke();
  }
  g.fillStyle = '#f0803c';
  for (const i of [11, 12, 13, 14, 15, 16, 23, 24]) {
    const p = lm[i];
    if (!p) continue;
    g.beginPath();
    g.arc(p.x * w, p.y * h, 5, 0, Math.PI * 2);
    g.fill();
  }
}

const Lazy = lazy(() => Promise.resolve({ default: BodyControlInner }));

export function BodyControl() {
  return (
    <Suspense fallback={<div className="bodyctl"><div className="bodyctl-overlay small dim">Loading…</div></div>}>
      <Lazy />
    </Suspense>
  );
}
