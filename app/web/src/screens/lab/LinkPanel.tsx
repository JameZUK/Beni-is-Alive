import { api } from '../../api';
import type { LinkState } from '../../api/types';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Sparkline } from '../../components/Sparkline';
import { Card, KV, Stat, StatusLine } from '../../components/ui';
import { useNow } from '../../hooks';
import { formatDuration, formatKbps, formatNumber, formatTime } from '../../lib/format';
import { toast, useApp } from '../../store';

const STATES: LinkState[] = ['disconnected', 'connecting', 'handshake', 'ready'];

function StateMachine({ state }: { state?: LinkState }) {
  const idx = state ? STATES.indexOf(state) : -1;
  return (
    <ol className="fsm" aria-label="Link state machine">
      {STATES.map((s, i) => (
        <li key={s} className={`fsm-step ${s === state ? 'current' : ''} ${idx > i ? 'done' : ''}`} aria-current={s === state ? 'step' : undefined}>
          <span className="fsm-dot" />
          {s}
        </li>
      ))}
      <li className={`fsm-step error ${state === 'error' ? 'current' : ''}`} aria-current={state === 'error' ? 'step' : undefined}>
        <span className="fsm-dot" />
        error
      </li>
    </ol>
  );
}

function Rate({ label, values, color, value }: { label: string; values: number[]; color: string; value: string }) {
  return (
    <div className="rate-card">
      <div className="row between">
        <span className="small dim">{label}</span>
        <strong className="mono">{value}</strong>
      </div>
      <Sparkline values={values} color={color} label={label} min={0} />
    </div>
  );
}

export default function LinkPanel() {
  const link = useApp((s) => s.link);
  const hist = useApp((s) => s.linkHistory);
  const ws = useApp((s) => s.ws);
  const now = useNow(1000);
  const u = link?.ucp;
  const last = hist.slice(-120);
  return (
    <div className="stack">
      <Card
        title="Link to Beni"
        sub={link ? `${link.target.host} · ${link.target.ip}:${link.target.port} · ${link.state} for ${formatDuration(now - link.since)}${ws.phase !== 'open' ? ' (last known)' : ''}` : 'No link status yet'}
        actions={
          <button
            type="button"
            className="btn small"
            onClick={async () => {
              try {
                await api.reconnect();
                toast('info', 'Reconnecting…');
              } catch (e) {
                toast('error', 'Reconnect failed', (e as Error).message);
              }
            }}
          >
            <Icon name="refresh" size={16} /> Reconnect
          </button>
        }
      >
        <StateMachine state={link?.state} />
        <StatusLine tone="err" className="mt-2">{link?.error}</StatusLine>
        <p className="xs faint" style={{ marginTop: 8 }}>
          Browser ↔ gateway WebSocket: {ws.phase}
          {ws.hello ? ` · protocol v${ws.hello.version} · ${ws.hello.mode}` : ''}
          {ws.connectedAt ? ` · since ${formatTime(ws.connectedAt, false)}` : ''}
        </p>
      </Card>

      <div className="grid-3 rates">
        <Rate label="RX" values={last.map((h) => h.rx)} color="var(--info)" value={formatKbps(u?.rx_kbps)} />
        <Rate label="TX" values={last.map((h) => h.tx)} color="var(--ok)" value={formatKbps(u?.tx_kbps)} />
        <Rate label="Video" values={last.map((h) => h.video)} color="var(--accent)" value={formatKbps(u?.video_kbps)} />
        <Rate label="RTT" values={last.map((h) => h.rtt ?? 0)} color="var(--warn)" value={u?.rtt_ms !== undefined ? `${Math.round(u.rtt_ms)} ms` : '—'} />
      </div>

      <Card title="UCP transport" sub="Reliable UDP (port 9007): datagrams, segments, ordering and acks">
        <div className="grid-3">
          <Stat label="RX datagrams" value={formatNumber(u?.rx_dgrams)} />
          <Stat label="RX segments" value={formatNumber(u?.rx_segs)} />
          <Stat label="In order" value={formatNumber(u?.in_order)} />
          <Stat label="Held" value={formatNumber(u?.held)} />
          <Stat label="Duplicates" value={formatNumber(u?.dup)} />
          <Stat label="TX acks" value={formatNumber(u?.tx_acks)} />
          <Stat label="Retransmits" value={formatNumber(u?.rexmit)} />
          <Stat label="rcv_nxt" value={formatNumber(u?.rcv_nxt)} />
          <Stat label="peer_una" value={u?.peer_una ?? '—'} />
        </div>
      </Card>

      <div className="grid-2">
        <Card title="Zenoh session">
          <KV
            items={[
              ['Our zid', <code key="z">{link?.zenoh.zid ?? '—'}</code>],
              ['Peer zid', <code key="p">{link?.zenoh.peer_zid ?? '—'}</code>],
              ['Lease', link?.zenoh.lease_ms !== undefined ? `${link.zenoh.lease_ms} ms` : '—'],
              ['Key expressions', link?.zenoh.keyexprs ?? '—'],
            ]}
          />
        </Card>
        <Card title="Secure channel (ch=2)">
          <KV
            items={[
              ['Session id', <code key="s">{link?.secure.sid ?? '—'}</code>],
              ['Seq TX / RX', link ? `${link.secure.seq_tx} / ${link.secure.seq_rx}` : '—'],
              ['Established', link?.secure.established_at ? `${formatTime(link.secure.established_at, false)} (${formatDuration(now - link.secure.established_at)} ago)` : '—'],
              ['Rekeys', link?.secure.rekeys ?? '—'],
            ]}
          />
        </Card>
      </div>

      <details className="details-plain">
        <summary>Raw LinkStatus</summary>
        <JsonView value={link} />
      </details>
    </div>
  );
}
