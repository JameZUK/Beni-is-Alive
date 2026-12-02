// Mock of the gateway's /api/firmware (beni/firmware.py): versions, one package, a staged install that walks
// through the phases on timers, and chunked browser uploads.
import type { FirmwareHistoryEntry, FirmwareJob, FirmwarePackage, FirmwarePlanRow, FirmwareStatus } from '../api';

type Obj = Record<string, unknown>;
type Reply = { status: number; body: unknown } | null;

const PARTS: [string, string, 'core' | 'motors' | 'accessories'][] = [
  ['0300', 'Main board (X5)', 'core'],
  ['0301', 'Camera board (A350)', 'core'],
  ['0500', 'Power board', 'core'],
  ['0A00', 'Battery', 'core'],
  ['0200', 'Hip motors', 'motors'],
  ['0201', 'Knee motors', 'motors'],
  ['0202', 'Wheel motors', 'motors'],
  ['023F', 'Head motor', 'motors'],
  ['0701', 'Motion Tracker · UWB', 'accessories'],
  ['0702', 'Motion Tracker · buttons', 'accessories'],
  ['0503', 'Charging base', 'accessories'],
];
const NAME = 'V26.10.28.04_0x3001_lz100-PRE-20260601-001_1GB.96a061.zip';
const vkey = (v: string | null | undefined) => (v ? v.split('.').map(Number) : []);
const newer = (a: string, b: string) => {
  const x = vkey(a);
  const y = vkey(b);
  for (let i = 0; i < 4; i++) if (x[i] !== y[i]) return (x[i] ?? 0) > (y[i] ?? 0);
  return false;
};

export class MockFirmware {
  versions: Record<string, string | null> = {
    '0300': '26.10.27.45', '0301': '26.10.27.45', '0500': '26.10.26.01', '0A00': '00.00.00.19',
    '0200': '26.09.12.77', '0201': '26.09.12.77', '0202': '26.09.12.77', '023F': '26.09.12.77',
    '0701': '26.09.18.52', '0702': '26.09.18.52', '0503': null,
  };
  packages: FirmwarePackage[] = [
    {
      file: NAME, size: 1035929866, version: '26.10.28.04', board: '0x3001', batch: 'lz100-PRE-20260601-001',
      sha256: '96a0612a672b56460250e8794430263f81a1c28195d8b63fbb5de8595b4fd6aa', matches_board: true, added: Date.now() / 1000 - 86400,
      parts: { '0300': '26.10.27.45', '0301': '26.10.27.45', '0500': '26.10.26.01', '0A00': '00.00.00.19', '0200': '26.09.12.77', '0201': '26.09.12.77', '0202': '26.09.12.77', '023F': '26.09.12.77', '0701': '26.10.19.52', '0702': '26.10.19.52', '0503': '26.10.26.99' },
      package_id: 'upgrade_20261028_26102804', created_at: '2026-10-28T12:01:24Z',
      details: {
        strategy: { max_concurrent: 2, global_timeout: 3600 },
        main_board: {
          system: 'LNX6.1.83_PL5.1_V1.1.1_20261028-1939',
          partitions: [
            { name: 'miniboot', slots: 'backup copy', anti_rollback: true, medium: 'emmc' },
            { name: 'uboot', slots: 'A/B', anti_rollback: true, medium: 'emmc' },
            { name: 'vbmeta', slots: 'A/B', anti_rollback: true, medium: 'emmc' },
            { name: 'boot', slots: 'A/B', anti_rollback: false, medium: 'emmc' },
            { name: 'system', slots: 'A/B', anti_rollback: false, medium: 'emmc' },
            { name: 'hbre', slots: 'A/B', anti_rollback: false, medium: 'emmc' },
            { name: 'mondo', slots: 'A/B', anti_rollback: false, medium: 'emmc' },
          ],
        },
        camera_board: { board: 'lz110_a350', build: '20261028113814_2e6237b5', built: '2026-10-28 11:38', commit: '2e6237b5', sdk_commit: 'abd22ab9d4ce453f75acf5792e5d0502ed467856', layout: 'common-plus-images-nand-v4', security: 'non-secure,secure-soc' },
        entries: [
          ['0200', 'ESC', '26.09.12.77', 33184], ['0201', 'ESC', '26.09.12.77', 33184], ['0202', 'ESC', '26.09.12.77', 33184], ['023F', 'ESC', '26.09.12.77', 33184],
          ['0300', 'X5', '26.10.27.45', 623885196], ['0301', 'A3', '26.10.27.45', 328296381], ['0500', 'CHARGER', '26.10.26.01', 43556],
          ['0503', 'CB', '26.10.26.99', 148568], ['0701', 'RC-UWB', '26.10.19.52', 151256], ['0702', 'RC-BTN', '26.10.19.52', 15864], ['0A00', 'BAT', '00.00.00.19', 37800],
        ].map(([part, type, version, size]) => ({ part: String(part), type: String(type), version: String(version), size: Number(size), built: '2026-10-28', mode: 'mass', plain: true, signed: false, required: true })),
      },
    },
  ];
  job: FirmwareJob | null = null;
  history: FirmwareHistoryEntry[] = [];
  hw: Record<string, [string, string]> = { '0300': ['0x3001', '00.00.00.00'], '0200': ['lz_zhu_p2', '00.00.00.00'], '0201': ['lz_zhu_p2', '00.00.00.00'], '0202': ['lz_zhu_p2', '00.00.00.00'], '023F': ['lz_zhu_p2', '00.00.00.00'], '0701': ['RC-UWB', '00.00.00.00'], '0702': ['RC-MCU', '00.00.00.01'] };
  incoming: Record<string, number> = {};
  lastInstall = { version: '26.10.28.04', state: 'SUCCEEDED', completedAt: Date.now() / 1000 - 6 * 86400, rebootAttempts: 1 };

  plan(p: FirmwarePackage): FirmwarePlanRow[] {
    return PARTS.map(([part, name, group]) => {
      const running = this.versions[part] ?? null;
      const target = p.parts?.[part] ?? null;
      const action = !target ? 'not in package' : !running ? 'not fitted' : running === target ? 'up to date' : newer(target, running) ? 'update' : 'reflash (older)';
      return { part, name, group, running, package: target, action };
    });
  }

  log(text: string, patch: Partial<FirmwareJob> = {}) {
    if (!this.job) return;
    Object.assign(this.job, patch, { updated: Date.now() / 1000 });
    this.job.log.push({ ts: Date.now() / 1000, text });
  }

  status(): FirmwareStatus {
    const busy = !!this.job && !['done', 'failed', 'cancelled'].includes(this.job.phase);
    return {
      device: { firmware: '26.10.28.4', hardware: '0x3001', sn: 'RAARDXXXXXXXXXXX' },
      versions: this.versions, versions_ts: Date.now() / 1000 - 30, versions_error: null,
      parts: PARTS.map(([part, name, group]) => ({ part, name, group, running: this.versions[part] ?? null, hardware: this.hw[part]?.[0] ?? null, loader: this.hw[part]?.[1] === '00.00.00.00' ? null : (this.hw[part]?.[1] ?? null), mass_product: false })),
      history: this.history,
      packages: this.packages,
      plans: Object.fromEntries(this.packages.map((p) => [p.file, this.plan(p)])),
      job: this.job, selected: busy ? this.job!.package : null,
      preflight: [
        { id: 'link', ok: true, text: 'Beni is connected' },
        { id: 'battery', ok: true, text: 'Battery 57% (needs 25 %)' },
        { id: 'folded', ok: true, text: 'Beni is sitting down, nobody driving' },
        { id: 'idle', ok: !busy, text: 'No other update running' },
      ],
      service: { checked: Date.now() / 1000, healthy: true, active: busy, last: this.lastInstall },
      progress: null, min_battery: 25,
    };
  }

  stage(name: string): Reply {
    const p = this.packages.find((x) => x.file === name);
    if (!p) return { status: 404, body: { detail: `no package called ${name}` } };
    if (this.job && !['done', 'failed', 'cancelled'].includes(this.job.phase)) return { status: 409, body: { detail: 'an update step is already running' } };
    this.job = { id: '30256355-3b40-835b-94ba-76e364ad64b4', package: name, version: p.version ?? '?', size: p.size, phase: 'uploading', sent: 0, total: p.size, started: Date.now() / 1000, log: [] };
    this.log('Task created on Beni; uploading');
    const tick = setInterval(() => {
      const j = this.job;
      if (!j || j.phase !== 'uploading') return clearInterval(tick);
      j.sent = Math.min(j.total ?? 0, (j.sent ?? 0) + 120e6);
      j.rate = 8.6e6;
      if (j.sent >= (j.total ?? 0)) {
        clearInterval(tick);
        this.log('Uploaded; Beni is checking it', { phase: 'verifying' });
        setTimeout(() => this.job?.phase === 'verifying' && this.log('Beni verified the package: ready to install', { phase: 'ready', beni_state: 'READY' }), 2500);
      }
    }, 700);
    return { status: 200, body: this.job };
  }

  install(confirm: string): Reply {
    const j = this.job;
    if (!j || j.phase !== 'ready') return { status: 409, body: { detail: 'nothing is staged: upload a package to Beni first' } };
    if (confirm !== j.version) return { status: 400, body: { detail: `type the version (${j.version}) to confirm` } };
    this.log('Installing (do not move Beni or its accessories)', { phase: 'installing', beni_state: 'INSTALLING', install_started: Date.now() / 1000 });
    setTimeout(() => this.log('Beni: AWAITING_REBOOT', { phase: 'rebooting', beni_state: 'AWAITING_REBOOT' }), 4000);
    setTimeout(() => this.log('Beni: CONFIRMING', { phase: 'confirming', beni_state: 'CONFIRMING' }), 8000);
    setTimeout(() => {
      const before = { ...this.versions };
      Object.assign(this.versions, { '0701': '26.10.19.52', '0702': '26.10.19.52' });
      const changed: Record<string, [string | null, string]> = { '0701': [before['0701'], '26.10.19.52'], '0702': [before['0702'], '26.10.19.52'] };
      this.lastInstall = { version: j.version, state: 'SUCCEEDED', completedAt: Date.now() / 1000, rebootAttempts: 1 };
      this.history = [{ ts: Date.now() / 1000, version: j.version, package: j.package, result: 'SUCCEEDED', changed }, ...this.history];
      this.log('Done: Motion Tracker · UWB 26.09.18.52 → 26.10.19.52, Motion Tracker · buttons 26.09.18.52 → 26.10.19.52', { phase: 'done', changed, result: 'SUCCEEDED' });
    }, 11000);
    return { status: 200, body: j };
  }

  handle(method: string, p: string, query: URLSearchParams, body: unknown): Reply {
    if (!p.startsWith('/firmware')) return null;
    const b = (body ?? {}) as Obj;
    if (method === 'GET' && p === '/firmware') return { status: 200, body: this.status() };
    if (method === 'POST' && p === '/firmware/stage') return this.stage(String(b.package ?? ''));
    if (method === 'POST' && p === '/firmware/install') return this.install(String(b.confirm ?? ''));
    if (method === 'POST' && p === '/firmware/cancel') {
      if (!this.job || ['installing', 'rebooting', 'confirming'].includes(this.job.phase)) return { status: 409, body: { detail: "the install has started and can't be stopped: let it finish" } };
      this.log('Cancelled on Beni (CANCELLED)', { phase: 'cancelled' });
      return { status: 200, body: this.job };
    }
    if (method === 'POST' && p === '/firmware/clear') {
      this.job = null;
      return { status: 200, body: { ok: true } };
    }
    if (method === 'DELETE' && p.startsWith('/firmware/packages/')) {
      const name = decodeURIComponent(p.slice('/firmware/packages/'.length));
      this.packages = this.packages.filter((x) => x.file !== name);
      return { status: 200, body: { ok: true, packages: this.packages } };
    }
    if (method === 'POST' && p === '/firmware/packages/upload') {
      const name = query.get('name') ?? '';
      const total = Number(query.get('total'));
      const offset = Number(query.get('offset'));
      const size = Number((b as { __bytes?: number }).__bytes ?? 0);
      if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,159}\.zip$/.test(name)) return { status: 400, body: { detail: 'the file must be a .zip with a plain name (letters, digits, . _ -)' } };
      if ((this.incoming[name] ?? 0) !== offset) return { status: 409, body: { detail: `expected offset ${this.incoming[name] ?? 0}` } };
      const done = offset + size;
      this.incoming[name] = done;
      if (done < total) return { status: 200, body: { received: done, total, done: false } };
      delete this.incoming[name];
      const pkg: FirmwarePackage = { file: name, size: total, version: (name.match(/^V(\d+\.\d+\.\d+\.\d+)/) ?? [])[1] ?? '?', board: '0x3001', sha256: null, hashing: true, matches_board: true, added: Date.now() / 1000, parts: { ...this.packages[0]?.parts } };
      this.packages = [pkg, ...this.packages];
      setTimeout(() => Object.assign(pkg, { sha256: 'c0ffee'.padEnd(64, '0'), hashing: false }), 3000);
      return { status: 200, body: { received: done, total, done: true, package: pkg } };
    }
    return { status: 404, body: { detail: 'unknown firmware route' } };
  }
}
