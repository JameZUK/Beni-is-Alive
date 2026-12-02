import { useId, useState } from 'react';
import { Outcome, useCommand } from '../../components/Command';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Callout, Card, KV, PageHead, SignalBars } from '../../components/ui';
import { build, CMD, WIFI_SECURITY } from '../../lib/commands';
import { findList, findNumber, STREAM } from '../../lib/derive';
import { hexToText } from '../../lib/hex';
import { useApp, useStream } from '../../store';

type Obj = Record<string, unknown>;
const text = (v: unknown) => (typeof v === 'string' ? (hexToText(v) ?? v) : '');
const bars = (rssi: number) => (rssi >= -55 ? 4 : rssi >= -65 ? 3 : rssi >= -75 ? 2 : 1);

function Status() {
  const device = useApp((s) => s.device);
  const link = useApp((s) => s.link);
  const perf = useStream(STREAM.perf);
  const rssi = findNumber(perf?.value, [/^rssi$/i]);
  return (
    <Card title="Connection">
      <KV
        items={[
          ['Beni IP', device?.network?.ip],
          ['Hostname', device?.network?.hostname],
          ['SSID', device?.network?.ssid],
          ['MAC', device?.network?.mac],
          ['Gateway target', link ? `${link.target.host} (${link.target.ip}:${link.target.port})` : '—'],
          ['Wi-Fi RSSI', rssi !== undefined ? `${rssi} dBm` : '—'],
          ['Wi-Fi / UCP up', perf?.value ? `${findNumber(perf.value, [/^wifi_?conn$/i]) ? 'yes' : 'no'} / ${findNumber(perf.value, [/^ucp_?conn$/i]) ? 'yes' : 'no'}` : '—'],
        ]}
      />
    </Card>
  );
}

function Scan({ onPick }: { onPick: (ssid: string, security: number) => void }) {
  const c = useCommand(CMD.wifiScan);
  const aps = (findList(c.last?.response, [/^aps$/i]) ?? []) as Obj[];
  const recent = text((c.last?.response as Obj | undefined)?.recentSsid);
  return (
    <Card
      title="Networks Beni can see"
      sub="nm/wifi_scan (takes up to 15 s)"
      actions={
        <button type="button" className="btn small" disabled={c.busy || c.noSchema} onClick={() => c.run((f) => build.wifiScan(f), { label: 'Wi-Fi scan', silent: true })}>
          <Icon name="search" size={16} /> Scan
        </button>
      }
    >
      {aps.length === 0 ? (
        <p className="small dim">{c.last ? 'No networks in the reply.' : 'Run a scan to list access points.'}</p>
      ) : (
        <ul className="list">
          {aps
            .slice()
            .sort((a, b) => Number(b.rssi ?? -100) - Number(a.rssi ?? -100))
            .map((ap, i) => {
              const ssid = text(ap.ssid) || '(hidden)';
              const rssi = Number(ap.rssi ?? -100);
              return (
                <li key={`${String(ap.bssid ?? i)}`}>
                  <button type="button" className="list-item" onClick={() => onPick(ssid, Number(ap.security ?? 3))}>
                    <SignalBars level={bars(rssi)} label={`${rssi} dBm`} />
                    <span className="grow">
                      <div className="title">{ssid}</div>
                      <div className="sub">
                        ch {String(ap.channel ?? '?')} · {rssi} dBm · {WIFI_SECURITY.find((s) => s.id === Number(ap.security))?.label ?? `security ${String(ap.security)}`}
                      </div>
                    </span>
                    <Icon name="chevronRight" size={18} />
                  </button>
                </li>
              );
            })}
        </ul>
      )}
      {recent && <p className="xs dim">Last joined: {recent}</p>}
      <Outcome r={c.last} />
    </Card>
  );
}

function Reprovision({ ssid, setSsid, security, setSecurity }: { ssid: string; setSsid: (s: string) => void; security: number; setSecurity: (n: number) => void }) {
  const c = useCommand(CMD.wifiConnect);
  const [psk, setPsk] = useState('');
  const [show, setShow] = useState(false);
  const id = useId();
  const pskBytes = new TextEncoder().encode(psk).length;
  const invalid = !ssid || (security !== 0 && (pskBytes < 8 || pskBytes > 63));
  return (
    <Card title="Move Beni to another Wi-Fi" sub="nm/wifi_connect — destructive" className="danger">
      <Callout kind="danger" icon="alert">
        Beni leaves its current network. If the new credentials are wrong, it may only be reachable again through its own access point (helper host provisioning runbook).
      </Callout>
      <form
        className="stack-sm"
        style={{ marginTop: 12 }}
        onSubmit={(e) => {
          e.preventDefault();
          if (invalid) return;
          void c.run((f) => build.wifiConnect(f, ssid, psk, security), { label: `Join ${ssid}`, confirmBody: `Beni will try to join “${ssid}”.` });
        }}
      >
        <div className="field">
          <label htmlFor={`${id}-ssid`}>SSID</label>
          <input id={`${id}-ssid`} className="input" value={ssid} onChange={(e) => setSsid(e.target.value)} autoComplete="off" autoCapitalize="off" spellCheck={false} />
        </div>
        <div className="field">
          <label htmlFor={`${id}-psk`}>Password</label>
          <div className="row">
            <input id={`${id}-psk`} className="input" type={show ? 'text' : 'password'} value={psk} onChange={(e) => setPsk(e.target.value)} autoComplete="new-password" aria-invalid={psk.length > 0 && security !== 0 && (pskBytes < 8 || pskBytes > 63)} />
            <button type="button" className="icon-btn" aria-label={show ? 'Hide password' : 'Show password'} onClick={() => setShow(!show)}>
              <Icon name="eye" size={20} />
            </button>
          </div>
          <div className="hint">{security === 0 ? 'Open network: no password.' : `${pskBytes} bytes (8–63). Sent at its real length, no padding.`}</div>
        </div>
        <div className="field">
          <label htmlFor={`${id}-sec`}>Security</label>
          <select id={`${id}-sec`} className="select" value={security} onChange={(e) => setSecurity(Number(e.target.value))}>
            {WIFI_SECURITY.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label} ({s.id})
              </option>
            ))}
          </select>
          <div className="hint">WPA2 is the proven choice: WPA3 failed with supplicantFail in live tests.</div>
        </div>
        <button type="submit" className="btn danger" disabled={invalid || c.busy || c.noSchema}>
          <Icon name="wifi" size={18} /> Join network…
        </button>
      </form>
      <Outcome r={c.last} />
    </Card>
  );
}

function ProvisionResult() {
  const c = useCommand(CMD.wifiProvisionResult);
  return (
    <Card
      title="Last provisioning result"
      sub="nm/wifi_provision_result"
      actions={
        <button type="button" className="btn small" disabled={c.busy || c.noSchema} onClick={() => c.run({}, { silent: true })}>
          Read
        </button>
      }
    >
      {c.last?.response ? <JsonView value={c.last.response} openDepth={1} /> : <p className="small dim">Not read yet.</p>}
    </Card>
  );
}

export default function NetworkPage() {
  const [ssid, setSsid] = useState('');
  const [security, setSecurity] = useState(3);
  return (
    <div>
      <PageHead title="Network" sub="Beni's Wi-Fi state. Changing networks is a destructive action." />
      <div className="grid-2">
        <div className="stack">
          <Status />
          <Scan
            onPick={(s, sec) => {
              setSsid(s);
              setSecurity(sec);
            }}
          />
        </div>
        <div className="stack">
          <Reprovision ssid={ssid} setSsid={setSsid} security={security} setSecurity={setSecurity} />
          <ProvisionResult />
        </div>
      </div>
    </div>
  );
}
