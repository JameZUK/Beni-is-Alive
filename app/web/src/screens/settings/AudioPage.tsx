import { useState } from 'react';
import { CommandButton, Outcome, useCommand } from '../../components/Command';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { QuickForm } from '../../components/QuickForm';
import { RobotSettingsCard } from '../../components/RobotSettingsCard';
import { Card, KV, Meter, PageHead } from '../../components/ui';
import { build, CMD } from '../../lib/commands';
import { findList, findNumber, STREAM } from '../../lib/derive';
import { hexToText } from '../../lib/hex';
import { useStream } from '../../store';

type Obj = Record<string, unknown>;
const text = (v: unknown) => (typeof v === 'string' ? (hexToText(v) ?? v) : v === undefined ? '' : String(v));
const mac = (v: unknown) => (typeof v === 'string' && /^[0-9a-f]{12}$/i.test(v) ? v.match(/../g)!.join(':').toUpperCase() : String(v ?? ''));

function MicStatus() {
  const s = useStream(STREAM.mic);
  const v = s?.value;
  const level = findNumber(v, [/^input_?level$/i]);
  return (
    <Card title="Microphone" sub="status/mic/status">
      <KV
        items={[
          ['Active source', findNumber(v, [/^active_?kind$/i]) ?? '—'],
          ['Active mic', mac((v as Obj | undefined)?.activeMac) || '—'],
          ['Switching', findNumber(v, [/^switching$/i]) ? 'Yes' : v ? 'No' : '—'],
          ['Record audio', findNumber(v, [/record_?audio_?enabled/i]) ? 'On' : v ? 'Off' : '—'],
          ['Last event', v ? `${findNumber(v, [/^last_?event_?kind$/i]) ?? '?'} (reason ${findNumber(v, [/^last_?event_?reason$/i]) ?? '?'})` : '—'],
        ]}
      />
      <div style={{ marginTop: 12 }}>
        <div className="small dim">Input level</div>
        <Meter value={level} max={100} label="Mic input level" />
      </div>
      <details className="details-plain">
        <summary>Raw</summary>
        <JsonView value={v} />
      </details>
    </Card>
  );
}

function SavedMics() {
  const s = useStream(STREAM.micSaved);
  const entries = (findList(s?.value, [/^entries$/i]) ?? []) as Obj[];
  const select = useCommand(CMD.micSource);
  const forget = useCommand(CMD.micForget);
  return (
    <Card title="Saved Bluetooth mics" sub="status/mic/saved_list">
      {entries.length === 0 ? (
        <p className="small dim">No saved mics reported.</p>
      ) : (
        <ul className="list">
          {entries.map((e, i) => (
            <li key={String(e.mac ?? i)} className="row wrap" style={{ padding: '10px 0' }}>
              <Icon name="mic" size={20} />
              <div className="grow">
                <div style={{ fontWeight: 600 }}>{text(e.name) || 'Mic'}</div>
                <div className="xs dim mono">
                  {mac(e.mac)} · state {String(e.state ?? '?')}
                  {e.batteryValid ? ` · battery ${String(e.batteryPct)}%` : ''}
                </div>
              </div>
              <button type="button" className="btn small" disabled={select.busy || select.noSchema} onClick={() => select.run((f) => build.micSource(f, 1, String(e.mac ?? '')), { label: `Use ${text(e.name) || 'mic'}` })}>
                Use
              </button>
              <button type="button" className="btn small danger" disabled={forget.busy || forget.noSchema} onClick={() => forget.run((f) => build.micForget(f, String(e.mac ?? '')), { label: `Forget ${text(e.name) || 'mic'}` })}>
                Forget
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="row wrap" style={{ marginTop: 8 }}>
        <button type="button" className="btn small ghost" disabled={select.busy || select.noSchema} onClick={() => select.run((f) => build.micSource(f, 0), { label: 'Use built-in mic' })}>
          Use built-in mic
        </button>
      </div>
      <Outcome r={forget.last ?? select.last} />
    </Card>
  );
}

function ScanMics() {
  const s = useStream(STREAM.micScan);
  const scanning = findNumber(s?.value, [/^scanning$/i]);
  const entries = (findList(s?.value, [/^entries$/i]) ?? []) as Obj[];
  const scan = useCommand(CMD.micScan);
  return (
    <Card
      title="Find mics"
      sub={`status/mic/scan_result${scanning ? ' · scanning…' : ''}`}
      actions={
        <button type="button" className="btn small primary" disabled={scan.busy || scan.noSchema} onClick={() => scan.run((f) => build.micScan(f, !scanning), { label: scanning ? 'Stop mic scan' : 'Scan for mics' })}>
          <Icon name="search" size={16} /> {scanning ? 'Stop' : 'Scan'}
        </button>
      }
    >
      {entries.length === 0 ? (
        <p className="small dim">No mics found yet. Put the mic in pairing mode and scan.</p>
      ) : (
        <ul className="list">
          {entries.map((e, i) => (
            <li key={String(e.mac ?? i)} className="row" style={{ padding: '8px 0' }}>
              <Icon name="mic" size={18} />
              <div className="grow small">
                {text(e.name) || 'Unknown'} <span className="xs dim mono">{mac(e.mac)}</span>
              </div>
              <span className="xs dim">{String(e.rssi ?? '?')} dBm</span>
              {e.saved ? <span className="badge ok">saved</span> : null}
            </li>
          ))}
        </ul>
      )}
      <Outcome r={scan.last} />
    </Card>
  );
}

function Speaker() {
  const [id, setId] = useState(1);
  const audio = useStream(STREAM.audio);
  const voice = useStream(STREAM.voiceLanguage);
  return (
    <Card title="Speaker & voice" sub="speaker/play · status/audio/status · capability/voice_language">
      <div className="row wrap">
        <label className="row small" style={{ gap: 8 }}>
          Sound effect
          <input className="input mono" style={{ width: 80 }} type="number" min={0} value={id} onChange={(e) => setId(Number(e.target.value) || 0)} />
        </label>
        <CommandButton path={CMD.speakerPlay} data={(f) => build.speaker(f, id)} label={`Play sound ${id}`} className="btn" icon="speaker">
          Play
        </CommandButton>
      </div>
      <div style={{ marginTop: 12 }}>
        <KV
          items={[
            ['Audio recording', findNumber(audio?.value, [/^record_?enabled$/i]) ? 'On' : audio?.value ? 'Off' : '—'],
            ['Voice language', findNumber(voice?.value, [/^current_?language$/i]) ?? '—'],
            ['Supported (mask)', (() => {
              const m = findNumber(voice?.value, [/^supported_?mask$/i]);
              return m === undefined ? '—' : `0x${m.toString(16)}`;
            })()],
          ]}
        />
      </div>
    </Card>
  );
}

export default function AudioPage() {
  return (
    <div>
      <PageHead title="Audio & mics" sub="Beni’s volume and voice, wireless mics, the input source and the speaker." />
      <div className="grid-2">
        <div className="stack">
          <RobotSettingsCard />
          <MicStatus />
          <SavedMics />
        </div>
        <div className="stack">
          <ScanMics />
          <Speaker />
          <Card title="Audio operation" sub="audio/op — operationType 0 = start intercom (Beni's mic audio), 1 = stop">
            <QuickForm path={CMD.audioOp} label="audio/op" />
          </Card>
        </div>
      </div>
    </div>
  );
}
