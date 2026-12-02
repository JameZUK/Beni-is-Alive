import { useState } from 'react';
import { Outcome, useCommand } from '../../components/Command';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { QuickForm } from '../../components/QuickForm';
import { BatteryGlyph, Card, KV, Meter, PageHead, Slider } from '../../components/ui';
import { useNow } from '../../hooks';
import { build, CMD } from '../../lib/commands';
import { findList, findNumber, STREAM } from '../../lib/derive';
import { timeAgo } from '../../lib/format';
import { useStream } from '../../store';

type Obj = Record<string, unknown>;

function RemoteCard({ e }: { e: Obj }) {
  const type = Number(e.receiverType ?? e.receiver_type ?? 0);
  const index = Number(e.receiverIndex ?? e.receiver_index ?? 0);
  const vibGet = useCommand(CMD.vibrationGet);
  const vibSet = useCommand(CMD.vibrationSet);
  const calib = useCommand(CMD.joystickCalib);
  const control = useCommand(CMD.accessoryControl);
  const [level, setLevel] = useState<number>();
  const battery = Number(e.battery ?? NaN);
  return (
    <section className="card" aria-label={`Remote ${String(e.snSuffix ?? index)}`}>
      <div className="row">
        <span className="icon-wrap game-icon">
          <Icon name="remote" size={24} />
        </span>
        <div className="grow">
          <h3>Remote {e.snSuffix ? `…${String(e.snSuffix)}` : `#${index}`}</h3>
          <div className="small dim">
            type {type} · index {index} · {String(e.rssi ?? '?')} dBm
          </div>
        </div>
        <span className="row" style={{ gap: 6 }}>
          <BatteryGlyph percent={Number.isFinite(battery) ? battery : undefined} charging={!!e.isCharging} />
          <span className="small">{Number.isFinite(battery) ? `${battery}%` : '—'}</span>
        </span>
      </div>
      <div className="stack-sm" style={{ marginTop: 12 }}>
        <Slider label="Vibration" value={level ?? 0} min={0} max={10} onChange={setLevel} />
        <div className="row wrap">
          <button
            type="button"
            className="btn small"
            disabled={vibGet.busy || vibGet.noSchema}
            onClick={async () => {
              const r = await vibGet.run((f) => build.receiver(f, type, index), { silent: true });
              const l = findNumber(r?.response, [/^level$/i]);
              if (l !== undefined) setLevel(l);
            }}
          >
            Read
          </button>
          <button type="button" className="btn small primary" disabled={vibSet.busy || vibSet.noSchema || level === undefined} onClick={() => vibSet.run((f) => build.receiver(f, type, index, { level }), { label: `Vibration ${level}` })}>
            Set vibration
          </button>
          <button type="button" className="btn small" disabled={calib.busy || calib.noSchema} onClick={() => calib.run((f) => build.receiver(f, type, index, { action: 1 }), { label: 'Start joystick calibration' })}>
            Calibrate stick
          </button>
          <button type="button" className="btn small ghost" disabled={control.busy || control.noSchema} onClick={() => control.run((f) => build.receiver(f, type, index, { action: 1 }), { label: 'Accessory control (action 1)' })}>
            Control (action 1)
          </button>
        </div>
        <Outcome r={vibSet.last ?? vibGet.last ?? calib.last ?? control.last} />
      </div>
    </section>
  );
}

function StickLive() {
  const raw = useStream(STREAM.rcJoystick);
  const fsm = useStream(STREAM.rcFsm);
  const cal = useStream(STREAM.rcCalib);
  const now = useNow(1000);
  const x = findNumber(raw?.value, [/^x$/i]);
  const y = findNumber(raw?.value, [/^y$/i]);
  // Raw ADC range unknown: assume 0..4095 centred at 2048 until calibrated.
  const nx = x === undefined ? 0 : Math.max(-1, Math.min(1, (x - 2048) / 2048));
  const ny = y === undefined ? 0 : Math.max(-1, Math.min(1, (y - 2048) / 2048));
  const progress = findNumber(cal?.value, [/^progress$/i]);
  return (
    <Card title="Remote live" sub={raw ? `rc/joystick_raw · ${timeAgo(raw.ts, now)}` : 'rc/joystick_raw not seen yet'}>
      <div className="row" style={{ alignItems: 'flex-start', gap: 20 }}>
        <svg width="120" height="120" viewBox="-1.1 -1.1 2.2 2.2" role="img" aria-label={`Remote stick x ${x ?? '—'} y ${y ?? '—'}`}>
          <circle r="1" fill="var(--surface-2)" stroke="var(--border-strong)" strokeWidth="0.02" />
          <path d="M-1 0H1M0 -1V1" stroke="var(--border)" strokeWidth="0.015" />
          <circle cx={nx} cy={-ny} r="0.12" fill="var(--accent)" />
        </svg>
        <div className="grow">
          <KV
            items={[
              ['Raw x / y', `${x ?? '—'} / ${y ?? '—'}`],
              ['FSM state', fsm?.value ? `${findNumber(fsm.value, [/^next_?state$/i]) ?? (fsm.value as Obj).state ?? '?'} (sub ${findNumber(fsm.value, [/^next_?sub$/i]) ?? '?'})` : '—'],
              ['Last key', findNumber(fsm?.value, [/^key_?id$/i]) ?? '—'],
              ['Calibration', progress !== undefined ? `${progress}% (status ${findNumber(cal?.value, [/^status$/i]) ?? '?'})` : '—'],
            ]}
          />
          {progress !== undefined && <Meter value={progress} label="Calibration progress" />}
        </div>
      </div>
    </Card>
  );
}

function AccessoryList() {
  const c = useCommand(CMD.accessoryList);
  const report = useStream(STREAM.accessoryReport);
  return (
    <Card
      title="Accessories"
      sub="common/accessory_list · accessory_activation_report"
      actions={
        <button type="button" className="btn small" disabled={c.busy || c.noSchema} onClick={() => c.run({}, { silent: true, label: 'Accessory list' })}>
          <Icon name="refresh" size={16} /> List
        </button>
      }
    >
      {c.last?.response ? <JsonView value={c.last.response} openDepth={1} /> : <p className="small dim">Run “List” to ask Beni for paired accessories.</p>}
      {report?.value != null && (
        <details className="details-plain">
          <summary>Last activation report</summary>
          <JsonView value={report.value} />
        </details>
      )}
    </Card>
  );
}

export default function AccessoriesPage() {
  const uwb = useStream(STREAM.uwb);
  const remotes = (findList(uwb?.value, [/^entries$/i]) ?? []) as Obj[];
  return (
    <div>
      <PageHead title="Remote & accessories" sub="The UWB remote, its buttons and vibration, and other paired accessories." />
      <div className="grid-2">
        <div className="stack">
          {remotes.length === 0 ? (
            <Card title="Remotes" sub="status/uwb/rc_status_list">
              <p className="small dim">No remote reported. Turn the remote on near Beni.</p>
            </Card>
          ) : (
            remotes.map((e, i) => <RemoteCard key={`${String(e.receiverType)}-${String(e.receiverIndex)}-${i}`} e={e} />)
          )}
          <StickLive />
        </div>
        <div className="stack">
          <AccessoryList />
          <Card title="Remote button modes" sub="rc/function_key_mode">
            <QuickForm path={CMD.functionKeyMode} label="Function key mode" />
          </Card>
          <Card title="Unpair accessory" sub="common/accessory_deactivate — destructive" className="danger">
            <QuickForm path={CMD.accessoryDeactivate} label="Deactivate accessory" submitLabel="Deactivate" />
          </Card>
        </div>
      </div>
    </div>
  );
}
