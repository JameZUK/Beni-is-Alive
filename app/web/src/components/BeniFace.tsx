// Beni's face: the app's signature. A rounded head with a dark visor and two glowing eyes whose shape and
// motion follow Beni's mood (lib/mood.ts): blinking when awake, closed and breathing when resting, wide with
// a pulsing ring when listening, an equaliser when hearing, looking up with dots when thinking, happy arcs
// when talking or doing tricks, scanning when looking, squinting with speed lines when driving.
import { useEffect } from 'react';
import { nudge } from '../lib/atRest';
import type { Mood } from '../lib/mood';

const EYE_X = [44, 76];

function Eyes({ mood }: { mood: Mood }) {
  if (mood === 'offline') {
    return (
      <g className="bf-eyes bf-eyes-off">
        {EYE_X.map((x) => (
          <rect key={x} x={x - 8} y={48} width={16} height={4} rx={2} />
        ))}
      </g>
    );
  }
  if (mood === 'resting' || mood === 'sleepy') {
    return (
      <g className="bf-eyes bf-eyes-closed">
        {EYE_X.map((x) => (
          <path key={x} d={`M ${x - 9} 48 Q ${x} ${mood === 'sleepy' ? 52 : 56} ${x + 9} 48`} />
        ))}
      </g>
    );
  }
  if (mood === 'speaking' || mood === 'tricks') {
    return (
      <g className="bf-eyes bf-eyes-happy">
        {EYE_X.map((x) => (
          <path key={x} d={`M ${x - 9} 54 Q ${x} 40 ${x + 9} 54`} />
        ))}
      </g>
    );
  }
  const h = mood === 'driving' ? 12 : mood === 'listening' || mood === 'hearing' ? 24 : 20;
  return (
    <g className={`bf-eyes bf-eyes-open bf-${mood}`}>
      {EYE_X.map((x) => (
        <rect key={x} x={x - 7} y={50 - h / 2} width={14} height={h} rx={7} />
      ))}
    </g>
  );
}

export function BeniFace({ mood, size = 120, recording, title }: { mood: Mood; size?: number; recording?: boolean; title?: string }) {
  useEffect(() => nudge(), [mood]); // a new mood (speaking, listening...) is worth moving for, even untouched
  return (
    <svg
      className={`beni-face mood-${mood}`}
      width={size}
      height={size * (100 / 120)}
      viewBox="0 0 120 100"
      role="img"
      aria-label={title ?? `Beni is ${mood}`}
    >
      {(mood === 'listening' || mood === 'hearing') && <rect className="bf-ring" x={6} y={12} width={108} height={82} rx={34} />}
      {/* antenna + LED */}
      <line className="bf-antenna" x1={60} y1={12} x2={60} y2={4} />
      <circle className={`bf-led ${recording ? 'rec' : ''}`} cx={60} cy={4} r={3.2} />
      {/* head + visor */}
      <rect className="bf-head" x={8} y={12} width={104} height={80} rx={32} />
      <rect className="bf-visor" x={18} y={24} width={84} height={56} rx={22} />
      <g className="bf-look">
        <Eyes mood={mood} />
      </g>
      {(mood === 'speaking' || mood === 'tricks') && (
        <>
          <ellipse className="bf-cheek" cx={30} cy={64} rx={6} ry={3.5} />
          <ellipse className="bf-cheek" cx={90} cy={64} rx={6} ry={3.5} />
        </>
      )}
      {mood === 'speaking' && (
        <g className="bf-mouth">
          {[52, 57, 62, 67].map((x, i) => (
            <rect key={x} x={x - 1.5} y={64} width={3} height={6} rx={1.5} style={{ animationDelay: `${i * 90}ms` }} />
          ))}
        </g>
      )}
      {mood === 'hearing' && (
        <g className="bf-eq">
          {[48, 54, 60, 66, 72].map((x, i) => (
            <rect key={x} x={x - 1.5} y={66} width={3} height={8} rx={1.5} style={{ animationDelay: `${i * 70}ms` }} />
          ))}
        </g>
      )}
      {mood === 'thinking' && (
        <g className="bf-dots">
          {[50, 60, 70].map((x, i) => (
            <circle key={x} cx={x} cy={70} r={2.6} style={{ animationDelay: `${i * 160}ms` }} />
          ))}
        </g>
      )}
      {(mood === 'resting' || mood === 'sleepy') && (
        <text className="bf-z" x={98} y={22}>
          z
        </text>
      )}
      {mood === 'driving' && (
        <g className="bf-speed">
          <line x1={2} y1={40} x2={10} y2={40} />
          <line x1={0} y1={52} x2={10} y2={52} />
          <line x1={3} y1={64} x2={10} y2={64} />
        </g>
      )}
      {mood === 'tricks' && (
        <g className="bf-sparkle">
          <path d="M104 8 l2 5 5 2 -5 2 -2 5 -2 -5 -5 -2 5 -2z" />
          <path d="M14 6 l1.4 3.4 3.4 1.4 -3.4 1.4 -1.4 3.4 -1.4 -3.4 -3.4 -1.4 3.4 -1.4z" />
        </g>
      )}
    </svg>
  );
}
