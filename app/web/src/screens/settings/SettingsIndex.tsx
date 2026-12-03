// Settings home: who this Beni is, then every section. A list on phones; on a wide pane the sections become cards
// with their descriptions (the split view's left column has the titles).
import { Link } from 'react-router';
import { BeniFace } from '../../components/BeniFace';
import { Icon } from '../../components/Icon';
import { useBeniMood } from '../../lib/mood';
import { useInstallPrompt } from '../../pwa';
import { useApp } from '../../store';
import { SET_GROUPS } from './nav';
import { DebugBundleButton, NativeItem } from './SettingsShell';

export default function SettingsIndex() {
  const device = useApp((s) => s.device);
  const health = useApp((s) => s.health);
  const mood = useBeniMood();
  const { canInstall, install } = useInstallPrompt();
  return (
    <div className="set-home">
      <section className="set-hero" aria-label="This Beni">
        <BeniFace mood={mood.mood} size={64} recording={mood.recording} />
        <div className="grow">
          <h2>{device?.name ?? 'Beni'}</h2>
          <p className="small dim mono break">{device ? `SN ${device.sn ?? '—'} · FW ${device.firmware ?? '—'}` : 'Not connected'}</p>
          {health && <p className="xs faint">Gateway v{health.version} · {health.mode}</p>}
        </div>
        {canInstall && (
          <button type="button" className="btn primary small" onClick={install}>
            <Icon name="install" size={16} /> Install app
          </button>
        )}
      </section>
      {SET_GROUPS.map((g) => (
        <section key={g.title} className="set-group" aria-label={g.title}>
          <h3 className="set-gtitle">{g.title}</h3>
          {g.hint && <p className="xs dim set-ghint">{g.hint}</p>}
          <div className="set-items">
            {g.items.map((it) =>
              it.native ? (
                <NativeItem key={it.to} item={it} className="set-item" withSub />
              ) : (
                <Link key={it.to} to={it.to} className={`set-item ${it.danger ? 'danger' : ''}`}>
                  <span className="set-ic">
                    <Icon name={it.icon} size={20} />
                  </span>
                  <span className="set-item-text">
                    <span className="set-item-t">{it.title}</span>
                    <span className="set-item-s">{it.sub}</span>
                  </span>
                  <Icon name="chevronRight" size={18} className="set-chev" />
                </Link>
              ),
            )}
            {g.title === 'Developer' && <DebugBundleButton className="set-item" />}
          </div>
        </section>
      ))}
    </div>
  );
}
