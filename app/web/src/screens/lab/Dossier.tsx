import { useEffect, useState } from 'react';
import { api } from '../../api';
import type { Health } from '../../api/types';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Card, KV, Spinner, StatusLine } from '../../components/ui';
import { downloadJson, stamp } from '../../lib/download';
import { refreshDevice, useApp } from '../../store';

export default function Dossier() {
  const device = useApp((s) => s.device);
  const loading = useApp((s) => s.deviceLoading);
  const error = useApp((s) => s.deviceError);
  const schema = useApp((s) => s.schema);
  const commands = useApp((s) => s.commands);
  const [health, setHealth] = useState<Health & Record<string, unknown>>();
  useEffect(() => {
    void refreshDevice();
    api.health().then((h) => setHealth(h as Health & Record<string, unknown>), () => undefined);
  }, []);
  const schemaFalse = commands?.filter((c) => c.schema === false).length ?? 0;
  return (
    <div className="stack">
      <Card
        title="Device dossier"
        sub="GET /api/device — every response used to build the device record, decoded"
        actions={
          <>
            <button type="button" className="btn small" onClick={() => void refreshDevice()} disabled={loading}>
              {loading ? <Spinner size={16} /> : <Icon name="refresh" size={16} />} Refresh
            </button>
            <button type="button" className="btn small ghost" disabled={!device} onClick={() => downloadJson(device, `beni-device-${stamp()}.json`)}>
              <Icon name="download" size={16} /> Export
            </button>
          </>
        }
      >
        <StatusLine tone="err">{error}</StatusLine>
        <KV
          items={[
            ['Serial', <code key="a">{device?.sn ?? '—'}</code>],
            ['Core board', <code key="b">{device?.core_board_sn ?? '—'}</code>],
            ['Firmware / HW / loader', device ? `${device.firmware ?? '—'} / ${device.hardware ?? '—'} / ${device.loader ?? '—'}` : '—'],
            ['Crypto batch', <code key="c">{device?.crypto?.batch_id ?? '—'}</code>],
            ['Activation', device ? `${device.activated ? 'activated' : 'not activated'} (state ${device.activation_state ?? '?'})` : '—'],
            ['Raw responses', device ? Object.keys(device.raw ?? {}).length : '—'],
          ]}
        />
      </Card>
      <Card title="Full record">
        <JsonView value={device} openDepth={2} maxHeight={640} />
      </Card>
      <div className="grid-2">
        <Card title="Gateway health" sub="GET /api/health">
          <JsonView value={health} />
        </Card>
        <Card title="Schema registry" sub="GET /api/schema">
          <KV
            items={[
              ['Messages', schema ? Object.keys(schema.messages ?? {}).length : '—'],
              ['Enums', schema ? Object.keys(schema.enums ?? {}).length : '—'],
              ['Commands', commands?.length ?? '—'],
              ['Without schema', commands ? schemaFalse : '—'],
            ]}
          />
          {schema && (
            <div className="row" style={{ marginTop: 12 }}>
              <button type="button" className="btn small ghost" onClick={() => downloadJson(schema, `beni-schema-${stamp()}.json`)}>
                <Icon name="download" size={16} /> Export schema
              </button>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
