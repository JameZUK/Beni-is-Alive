import { describe, expect, it } from 'vitest';
import { deriveBattery, deriveRecording, deriveStorage, deriveTargets, deriveTracking, linkQuality, resolutionLabel } from './derive';
import { fieldNamed } from './schema';
import { build } from './commands';
import type { Field, LinkStatus } from '../api/types';

describe('derive (real registry field names)', () => {
  it('reads PmuOsdStatus.soc and the simulator battery_pct', () => {
    expect(deriveBattery({ soc: 82, powerBits: 0, abnormalFlags: 0, _tags: { 1: 82 } }).percent).toBe(82);
    expect(deriveBattery({ battery_pct: 82.7, charging: false }).percent).toBeCloseTo(82.7);
    expect(deriveBattery({ battery_pct: 50, charging: true }).charging).toBe(true);
  });

  it('prefers the SD card and treats *Space as MB', () => {
    const s = deriveStorage({ internalUsedSpace: 2112, internalTotalSpace: 8192, sdUsedSpace: 64200, sdTotalSpace: 121800, sdStatus: 1 });
    expect(s.sd).toBe(true);
    expect(s.total).toBe(121800 * 1024); // KiB (live 2026-11-17: internal 32 GiB = 33554432)
    expect(s.free).toBe((121800 - 64200) * 1024);
    expect(deriveStorage({ sd_present: true, total_mb: 1000, free_mb: 250 })).toMatchObject({ present: true, used: 750 * 1024 * 1024 });
  });

  it('maps CameraStatus.recState and resolution', () => {
    expect(deriveRecording({ recState: 1, curRecWidth: 3840, curRecHeight: 2160, recFrameRate: 60 })).toMatchObject({ recording: true, width: 3840, fps: 60 });
    expect(deriveRecording({ recState: 0 }).recording).toBe(false);
    expect(deriveRecording({ recording: true, rec_seconds: 12, mode_id: 5 })).toMatchObject({ recording: true, elapsedS: 12, modeId: 5 });
  });

  it('maps TrackingStatus.status and target_data boxes (centre-based, normalised)', () => {
    expect(deriveTracking({ status: 1, trackingId: 4, targetType: 1, horizontalDis: 200 })).toMatchObject({ enabled: true, targetId: 4, distance: 200 });
    expect(deriveTracking({ enabled: false }).enabled).toBe(false);
    const f = deriveTargets({ targetCount: 1, targets: [{ id: 7, centerPosX: 0.5, centerPosY: 0.5, width: 0.2, height: 0.4, targetState: 1 }] });
    expect(f.boxes).toHaveLength(1);
    expect(f.boxes[0]).toMatchObject({ id: '7', primary: true });
    expect(f.boxes[0].x).toBeCloseTo(0.4);
    expect(f.boxes[0].y).toBeCloseTo(0.3);
  });

  it('grades link quality', () => {
    const link = { state: 'ready', ucp: { rtt_ms: 30 } } as unknown as LinkStatus;
    expect(linkQuality(link).level).toBe(4);
    expect(linkQuality({ ...link, state: 'handshake' } as LinkStatus).level).toBe(0);
    expect(linkQuality(link, false).label).toBe('Gateway offline');
  });

  it('labels resolutions', () => {
    expect(resolutionLabel('3840x2160')).toBe('4K');
    expect(resolutionLabel('4K')).toBe('4K');
  });
});

describe('command builders', () => {
  const wifi: Field[] = ['ssidLen', 'ssid', 'pskLen', 'psk', 'security'].map((name, i) => ({ tag: i + 1, name, type: name.endsWith('Len') || name === 'security' ? 'uint32' : 'bytes' }));

  it('resolves schema names case/underscore-insensitively', () => {
    expect(fieldNamed(wifi, 'ssid_len')).toBe('ssidLen');
    expect(fieldNamed(undefined, 'ssid_len', 'ssidLen')).toBe('ssid_len');
  });

  it('encodes wifi_connect with real lengths and hex bytes', () => {
    expect(build.wifiConnect(wifi, 'HOMEWIFI', 'secret12', 3)).toEqual({ ssidLen: 8, ssid: '484f4d4557494649', pskLen: 8, psk: '7365637265743132', security: 3 });
  });
});

describe('deriveStorage', () => {
  it('reads Beni storage status as KiB (live values)', () => {
    const s = deriveStorage({ internalUsedSpace: 63776, internalTotalSpace: 33554432, sdUsedSpace: 0, sdTotalSpace: 0, sdStatus: 0 });
    expect(s.total).toBe(32 * 1024 ** 3);
    expect(s.used).toBe(63776 * 1024);
    expect(s.free).toBe(32 * 1024 ** 3 - 63776 * 1024);
    expect(s.sd).toBe(false);
    expect(s.present).toBe(false);
  });
  it('prefers a ready SD card', () => {
    const s = deriveStorage({ internalUsedSpace: 1, internalTotalSpace: 2, sdUsedSpace: 1024, sdTotalSpace: 4096, sdStatus: 1 });
    expect(s.sd).toBe(true);
    expect(s.free).toBe(3072 * 1024);
  });
});
