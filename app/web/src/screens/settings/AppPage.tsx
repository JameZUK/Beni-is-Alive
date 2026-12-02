import { useEffect, useState } from 'react';
import { api } from '../../api';
import type { GatewayConfig } from '../../api/types';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Card, ChipGroup, KV, PageHead, Spinner, StatusLine } from '../../components/ui';
import { applyAccent, applyTheme, currentAccent, currentTheme, DEFAULT_ACCENT, type ThemeChoice } from '../../lib/prefs';
import { formatDuration } from '../../lib/format';
import { useInstallPrompt } from '../../pwa';
import { refreshHealth, toast, useApp } from '../../store';

const SWATCHES = [DEFAULT_ACCENT, '#4cc2ff', '#7c8cff', '#3ddc97', '#ffd23f', '#ff5fa2'];

function Appearance() {
  const [theme, setTheme] = useState<ThemeChoice>(currentTheme());
  const [accent, setAccent] = useState(currentAccent());
  return (
    <Card title="Appearance">
      <div className="stack">
        <div className="stack-sm">
          <div className="small dim" style={{ fontWeight: 600 }}>
            Theme
          </div>
          <ChipGroup
            label="Theme"
            value={theme}
            onChange={(t) => {
              setTheme(t);
              applyTheme(t);
            }}
            options={[
              { value: 'dark', label: 'Dark' },
              { value: 'light', label: 'Light' },
              { value: 'system', label: 'System' },
            ]}
          />
        </div>
        <div className="stack-sm">
          <div className="small dim" style={{ fontWeight: 600 }}>
            Accent
          </div>
          <div className="row wrap" role="radiogroup" aria-label="Accent colour">
            {SWATCHES.map((c) => (
              <button
                key={c}
                type="button"
                role="radio"
                aria-checked={accent.toLowerCase() === c}
                aria-label={c}
                className="swatch"
                style={{ background: c }}
                onClick={() => {
                  setAccent(c);
                  applyAccent(c);
                }}
              />
            ))}
            <label className="row small" style={{ gap: 6 }}>
              <input
                type="color"
                value={accent}
                onChange={(e) => {
                  setAccent(e.target.value);
                  applyAccent(e.target.value);
                }}
                aria-label="Custom accent colour"
                style={{ width: 44, height: 44, border: 0, background: 'none', padding: 0 }}
              />
              custom
            </label>
          </div>
        </div>
        <p className="xs faint">Defaults live in src/styles/theme.css as CSS variables (accent, radii, fonts).</p>
      </div>
    </Card>
  );
}

function Install() {
  const { canInstall, install, standalone, iosHint } = useInstallPrompt();
  const [swVersion, setSwVersion] = useState<string>();
  useEffect(() => {
    const ctrl = navigator.serviceWorker?.controller;
    if (!ctrl) return;
    const onMsg = (e: MessageEvent) => {
      if (e.data?.type === 'SW_VERSION') setSwVersion(e.data.version);
    };
    navigator.serviceWorker.addEventListener('message', onMsg);
    ctrl.postMessage({ type: 'GET_VERSION' });
    return () => navigator.serviceWorker.removeEventListener('message', onMsg);
  }, []);
  return (
    <Card title="App">
      <KV
        items={[
          ['Installed', standalone ? 'Yes (standalone)' : 'No (browser tab)'],
          ['Offline shell', swVersion ? `cached · ${swVersion}` : navigator.serviceWorker?.controller ? 'active' : 'not active (needs HTTPS)'],
          ['Build', import.meta.env.MODE],
        ]}
      />
      <div className="row wrap" style={{ marginTop: 12 }}>
        {canInstall && (
          <button type="button" className="btn primary" onClick={install}>
            <Icon name="install" size={18} /> Install Beni Local
          </button>
        )}
        {iosHint && <p className="small dim">On iPhone/iPad: Share → Add to Home Screen.</p>}
        <button
          type="button"
          className="btn ghost"
          onClick={() => {
            try {
              Object.keys(localStorage)
                .filter((k) => k.startsWith('beni.'))
                .forEach((k) => localStorage.removeItem(k));
              toast('ok', 'Local preferences cleared');
            } catch {
              toast('error', 'Could not clear storage');
            }
          }}
        >
          Clear local preferences
        </button>
      </div>
    </Card>
  );
}

function Gateway() {
  const health = useApp((s) => s.health);
  const healthError = useApp((s) => s.healthError);
  const [config, setConfig] = useState<GatewayConfig>();
  const [err, setErr] = useState<string>();
  const [host, setHost] = useState('');
  const [port, setPort] = useState('');
  const [saving, setSaving] = useState(false);
  const load = async () => {
    try {
      const c = await api.config();
      setConfig(c);
      setErr(undefined);
      const hosts = (c.beni_hosts as string[] | undefined) ?? (c.beni_host ? [c.beni_host] : []);
      setHost(hosts[0] ?? '');
      setPort(c.beni_port !== undefined ? String(c.beni_port) : '');
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  useEffect(() => {
    void load();
    void refreshHealth();
  }, []);
  return (
    <Card title="Gateway" sub="GET/PUT /api/config (no secrets)">
      <KV
        items={[
          ['Status', health ? (health.ok ? 'OK' : 'Degraded') : (healthError ?? '—')],
          ['Mode', health?.mode],
          ['Version', health?.version],
          ['Uptime', health ? formatDuration(health.uptime_s * 1000) : '—'],
        ]}
      />
      <StatusLine tone="err" className="mt-2">{err}</StatusLine>
      <form
        className="stack-sm"
        style={{ marginTop: 16 }}
        onSubmit={async (e) => {
          e.preventDefault();
          setSaving(true);
          try {
            const patch: GatewayConfig = { beni_port: Number(port) || undefined };
            if (config && 'beni_hosts' in config) patch.beni_hosts = [host, ...((config.beni_hosts as string[]) ?? []).filter((h) => h !== host)];
            else patch.beni_host = host;
            await api.putConfig(patch);
            toast('ok', 'Gateway config saved');
            void load();
          } catch (e2) {
            toast('error', 'Save failed', (e2 as Error).message);
          } finally {
            setSaving(false);
          }
        }}
      >
        <div className="grid-2" style={{ gap: 12 }}>
          <div className="field">
            <label htmlFor="cfg-host">Beni host</label>
            <input id="cfg-host" className="input mono" value={host} onChange={(e) => setHost(e.target.value)} autoCapitalize="off" spellCheck={false} />
          </div>
          <div className="field">
            <label htmlFor="cfg-port">Beni UDP port</label>
            <input id="cfg-port" className="input mono" inputMode="numeric" value={port} onChange={(e) => setPort(e.target.value)} />
          </div>
        </div>
        <div className="row">
          <button type="submit" className="btn primary small" disabled={saving || !config}>
            {saving ? <Spinner size={16} /> : null} Save
          </button>
          <button type="button" className="btn small ghost" onClick={() => void load()}>
            Reload
          </button>
        </div>
      </form>
      {config && (
        <details className="details-plain">
          <summary>Full config</summary>
          <JsonView value={config} />
        </details>
      )}
    </Card>
  );
}

export default function AppPage() {
  return (
    <div>
      <PageHead title="App & gateway" sub="This app, its look, and the gateway it talks to." />
      <div className="grid-2">
        <div className="stack">
          <Install />
          <Appearance />
        </div>
        <Gateway />
      </div>
    </div>
  );
}
