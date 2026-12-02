import { api } from '../../api';
import { CommandButton, ConsoleLink, useCommand } from '../../components/Command';
import { Icon, type IconName } from '../../components/Icon';
import { Callout, Card, DangerBadge, PageHead } from '../../components/ui';
import { CMD } from '../../lib/commands';
import { toast } from '../../store';

const ACTIONS: { path: string; title: string; desc: string; icon: IconName }[] = [
  { path: CMD.factoryReset, title: 'Factory reset', desc: 'Erases settings and clears the account binding (activation is kept). Beni needs re-provisioning over Bluetooth afterwards.', icon: 'power' },
  { path: CMD.deactivate, title: 'Deactivate device', desc: 'Revokes the activation: Beni then refuses to stand up after 5 stand-ups, and re-activating needs Mondo’s cloud and app. Not reversible locally.', icon: 'shield' },
  { path: CMD.vtResetConn, title: 'Forget paired phones', desc: 'vt/reset_conn: wipes Beni’s list of paired app devices (it is not a video reset). This gateway has to pair again afterwards.', icon: 'refresh' },
  { path: CMD.pnlQuery, title: 'Query PNL mode', desc: 'Reads the PNL mode (meaning not yet known).', icon: 'info' },
];

function ActionRow({ a }: { a: (typeof ACTIONS)[number] }) {
  const c = useCommand(a.path);
  return (
    <li className="manage-row">
      <span className="icon-wrap" style={c.info?.danger === 'destructive' ? { color: 'var(--danger)' } : undefined}>
        <Icon name={a.icon} size={20} />
      </span>
      <div className="grow">
        <div className="row" style={{ gap: 8 }}>
          <strong>{a.title}</strong>
          <DangerBadge danger={c.info?.danger} />
        </div>
        <p className="small dim">{a.desc}</p>
        <p className="xs faint">
          <code>{a.path}</code>
          {c.noSchema ? ' · no schema: sends an empty request' : ''} · <ConsoleLink path={a.path}>console</ConsoleLink>
        </p>
      </div>
      <CommandButton path={a.path} label={a.title} needsFields={false} className={c.info?.danger === 'destructive' ? 'btn danger' : 'btn'} showDanger={false}>
        Run
      </CommandButton>
    </li>
  );
}

export default function ManagePage() {
  return (
    <div>
      <PageHead title="Device management" sub="Resets and lifecycle actions." />
      <Callout kind="danger" icon="alert">
        Destructive actions ask you to type the command path before anything is sent, and the gateway refuses them without that confirmation.
      </Callout>
      <div className="grid-2" style={{ marginTop: 16 }}>
        <Card title="Beni" className="flush-list">
          <ul className="list">
            {ACTIONS.map((a) => (
              <ActionRow key={a.path} a={a} />
            ))}
          </ul>
        </Card>
        <Card title="Gateway link">
          <p className="small dim">Tear down and rebuild the gateway's encrypted session to Beni (UCP + zenoh + secure channel). Safe; takes a few seconds.</p>
          <div className="row" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="btn"
              onClick={async () => {
                try {
                  await api.reconnect();
                  toast('info', 'Reconnecting to Beni…');
                } catch (e) {
                  toast('error', 'Reconnect failed', (e as Error).message);
                }
              }}
            >
              <Icon name="refresh" size={18} /> Reconnect link
            </button>
          </div>
          <p className="xs faint" style={{ marginTop: 12 }}>
            Wi-Fi changes live under Settings → Network; OTA under Firmware; storage formatting under Gallery.
          </p>
        </Card>
      </div>
    </div>
  );
}
