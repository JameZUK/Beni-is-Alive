// The Drive screen's tools: every Drive function in eight tools (Options, Follow, Map, Camera, Shots, Sound,
// Senses, Body), picked from the chip row under the picture (Pilot.tsx). On phones and upright iPads the open tool
// takes the picture's place (the picture drops to a picture-in-picture); on a sideways iPad it is docked on the
// right. A tool stays mounted once visited (so the gamepad, tilt drive and map keep working when you switch away or
// close it); Body only runs while it is open because it holds the selfie camera.
import { useEffect, useState } from 'react';
import { loadPref, savePref } from '../../lib/prefs';
import { Beni3DPanel } from '../Beni3DPanel';
import { BodyControl } from '../BodyControl';
import { EyesPanel } from '../EyesPanel';
import { Icon, type IconName } from '../Icon';
import { IntercomPanel } from '../IntercomPanel';
import { PlacesMap } from '../PlacesMap';
import { SensesCard } from '../SensesCard';
import { SoundBoard } from '../SoundBoard';
import { TrackBar, TrackOptions, type FollowCtl } from '../TrackHud';
import { SwitchRow } from '../ui';
import { AdvancedCamera, CameraControls, CameraMoves, CinematicShots, ModePicker, PreRecord, ProControls } from './CameraTools';
import type { DriveCtl } from './DriveControls';
import { DriveOptions } from './DriveOptions';

export type ToolTab = 'drive' | 'follow' | 'map' | 'camera' | 'shots' | 'sound' | 'senses' | 'body';
export const TOOL_TABS: { id: ToolTab; label: string; title: string; icon: IconName }[] = [
  { id: 'drive', label: 'Options', title: 'Drive options', icon: 'sliders' },
  { id: 'follow', label: 'Follow', title: 'Follow me', icon: 'tracking' },
  { id: 'map', label: 'Map', title: 'Map', icon: 'map' },
  { id: 'camera', label: 'Camera', title: 'Camera', icon: 'camera' },
  { id: 'shots', label: 'Shots', title: 'Shots', icon: 'sparkles' },
  { id: 'sound', label: 'Sound', title: 'Sound & eyes', icon: 'speaker' },
  { id: 'senses', label: 'Senses', title: 'Senses', icon: 'hand' },
  { id: 'body', label: 'Body', title: 'Body control', icon: 'run' },
];

function Sec({ title, children, note }: { title: string; children: React.ReactNode; note?: string }) {
  return (
    <section className="d-sec" aria-label={title}>
      <h3 className="d-h">{title}</h3>
      {note && <p className="xs dim">{note}</p>}
      {children}
    </section>
  );
}

function FollowTab({ ctl }: { ctl: FollowCtl }) {
  return (
    <div className="d-stack">
      <Sec title="Follow me" note="Watch keeps the camera on someone while Beni stays put. Follow and Side make Beni drive after them. Tap a person on the video to pick who.">
        <TrackBar ctl={ctl} />
      </Sec>
      {ctl.mode !== 'off' && (
        <Sec title="Options">
          <TrackOptions ctl={ctl} />
        </Sec>
      )}
    </div>
  );
}

function MapTab() {
  const [map3d, setMap3d] = useState<boolean>(() => loadPref<boolean>('beni.map3d', false));
  useEffect(() => savePref('beni.map3d', map3d), [map3d]);
  return (
    <div className="d-stack">
      <div className="d-sec">
        <div className="d-sec-head">
          <h3 className="d-h">Where Beni is</h3>
          <div className="seg" role="tablist" aria-label="Map view">
            <button type="button" role="tab" aria-selected={!map3d} className={`seg-btn ${!map3d ? 'on' : ''}`} onClick={() => setMap3d(false)}>
              2D
            </button>
            <button type="button" role="tab" aria-selected={map3d} className={`seg-btn ${map3d ? 'on' : ''}`} onClick={() => setMap3d(true)}>
              3D
            </button>
          </div>
        </div>
        {map3d ? <Beni3DPanel /> : <PlacesMap />}
      </div>
    </div>
  );
}

function CameraTab({ grid, setGrid }: { grid: boolean; setGrid: (g: boolean) => void }) {
  return (
    <div className="d-stack">
      <Sec title="Live view">
        <SwitchRow title="Rule-of-thirds grid" sub="Over the live video" checked={grid} onChange={setGrid} />
        <p className="xs dim">Tap the LIVE label on the video to switch between WebRTC and MJPEG.</p>
      </Sec>
      <Sec title="Video mode">
        <ModePicker />
      </Sec>
      <Sec title="Lens">
        <CameraControls />
      </Sec>
      <Sec title="Pre-record">
        <PreRecord />
      </Sec>
      <Sec title="Exposure">
        <ProControls />
        <AdvancedCamera />
      </Sec>
    </div>
  );
}

function ShotsTab() {
  return (
    <div className="d-stack">
      <Sec title="One-tap shots">
        <CinematicShots />
      </Sec>
      <Sec title="Custom moves" note="Experimental.">
        <CameraMoves />
      </Sec>
    </div>
  );
}

function SoundTab() {
  return (
    <div className="d-stack">
      <div className="d-sec">
        <EyesPanel />
      </div>
      <div className="d-sec">
        <SoundBoard />
      </div>
      <div className="d-sec">
        <IntercomPanel />
      </div>
    </div>
  );
}

export function ToolPanel({
  tab,
  variant,
  onClose,
  c,
  follow,
  grid,
  setGrid,
  shown,
}: {
  tab: ToolTab;
  /** stage: in the picture's place; dock: beside it (sideways iPad) */
  variant: 'stage' | 'dock';
  onClose: () => void;
  c: DriveCtl;
  follow: FollowCtl;
  grid: boolean;
  setGrid: (g: boolean) => void;
  /** false while no tool is open: it stays mounted (gamepad, tilt keep running). */
  shown: boolean;
}) {
  const [seen, setSeen] = useState<ToolTab[]>(() => (tab === 'drive' ? ['drive'] : ['drive', tab]));
  useEffect(() => setSeen((s) => (s.includes(tab) ? s : [...s, tab])), [tab]);
  const cur = TOOL_TABS.find((t) => t.id === tab) ?? TOOL_TABS[0];
  const pane = (id: ToolTab) => {
    switch (id) {
      case 'drive':
        return <DriveOptions c={c} />;
      case 'follow':
        return <FollowTab ctl={follow} />;
      case 'map':
        return <MapTab />;
      case 'camera':
        return <CameraTab grid={grid} setGrid={setGrid} />;
      case 'shots':
        return <ShotsTab />;
      case 'sound':
        return <SoundTab />;
      case 'senses':
        return <SensesCard />;
      case 'body':
        return <BodyControl />;
    }
  };
  return (
    <div className={`d-tools v-${variant}`} hidden={!shown} id="drive-tool" role="region" aria-label={cur.title}>
      <div className="d-tools-head">
        <Icon name={cur.icon} size={20} />
        <h2 className="d-tools-title">{cur.title}</h2>
        <button type="button" className="icon-btn" aria-label={variant === 'stage' ? 'Close and show the camera' : 'Close'} title="Close (Esc)" onClick={onClose}>
          <Icon name="x" size={20} />
        </button>
      </div>
      <div className="d-tools-body">
        {seen.map((id) =>
          id === 'body' && (tab !== 'body' || !shown) ? null : (
            <div key={id} hidden={id !== tab} className="d-pane">
              {pane(id)}
            </div>
          ),
        )}
      </div>
    </div>
  );
}
