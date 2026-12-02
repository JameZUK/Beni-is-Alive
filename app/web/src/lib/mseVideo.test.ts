import { describe, expect, it } from 'vitest';
import { hevcCodec, initEnd } from './mseVideo';

const box = (type: string, body: number[]) => {
  const n = 8 + body.length;
  return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255, ...[...type].map((c) => c.charCodeAt(0)), ...body];
};
const hex = (h: string) => h.match(/../g)!.map((x) => parseInt(x, 16));

/** ftyp + moov(… <entry> … hvcC <head>) + the first moof, as the gateway's fMP4 relay sends it. */
function init(entry: string, hvcc: string) {
  const ftyp = box('ftyp', hex('69736f6d00000200'));
  const moov = box('moov', [...box(entry, new Array(78).fill(0)), ...box('hvcC', [...hex(hvcc), 0xf0, 0, 0xfc])]);
  return new Uint8Array([...ftyp, ...moov, ...box('moof', [0, 0, 0, 0])]);
}

describe('fMP4 init segment', () => {
  it("reads the codec string from hvcC (the bytes ffmpeg wrote for a 960x720@60 HEVC Main stream)", () => {
    expect(hevcCodec(init('hev1', '01016000000090000000000078'))).toBe('hev1.1.6.L120.90');
  });

  it('handles hvc1, high tier, Main 10 and several constraint bytes', () => {
    // profile_space 0, tier 1, profile 2; compat bit 2 -> reversed 0x4; constraints b0 01; level 150
    expect(hevcCodec(init('hvc1', '0122200000' + '00b0010000000096'))).toBe('hvc1.2.4.H150.b0.1');
  });

  it('finds where the init segment ends, and waits while the moov is cut off', () => {
    const b = init('hev1', '01016000000090000000000078');
    const end = initEnd(b);
    expect(String.fromCharCode(...b.subarray(end + 4, end + 8))).toBe('moof');
    expect(initEnd(b.subarray(0, end - 1))).toBe(-1);
    expect(hevcCodec(new Uint8Array(40))).toBeNull();
  });
});
