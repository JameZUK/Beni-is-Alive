#!/usr/bin/env node
// Generates the Beni Local app icons (our own design: a lens inside tracking brackets).
// Pure Node (zlib only): shapes are rasterised with 5x5 supersampling and written as RGBA PNGs.
// Output: public/icons/{icon-192,icon-512,maskable-192,maskable-512,apple-touch-icon}.png and
// public/icons/icon.svg + public/favicon.svg (same geometry as vector).
//
// Retheme: change ACCENT / BG_* below and run `npm run icons`.
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';

const ACCENT = [0xff, 0x7a, 0x45];
const BG_A = [0x1c, 0x21, 0x2b];
const BG_B = [0x0a, 0x0c, 0x10];
const CREAM = [0xf6, 0xf1, 0xea];
const INK = [0x0a, 0x0c, 0x10];

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'public');
mkdirSync(join(root, 'icons'), { recursive: true });

// ---- geometry (unit square, y down) --------------------------------------------------------
const roundRect = (cx, cy, hw, hh, r) => (x, y) => {
  const qx = Math.abs(x - cx) - (hw - r);
  const qy = Math.abs(y - cy) - (hh - r);
  const ox = Math.max(qx, 0);
  const oy = Math.max(qy, 0);
  return Math.hypot(ox, oy) + Math.min(Math.max(qx, qy), 0) - r <= 0;
};
const circle = (cx, cy, r) => (x, y) => (x - cx) ** 2 + (y - cy) ** 2 <= r * r;
const ring = (cx, cy, r, t) => (x, y) => {
  const d = Math.hypot(x - cx, y - cy);
  return d <= r + t / 2 && d >= r - t / 2;
};

/** Foreground layers scaled by s about the centre. */
function motif(s) {
  const c = 0.5;
  const S = (v) => c + (v - c) * s;
  const L = (v) => v * s;
  const half = 0.3;
  const arm = 0.12;
  const th = 0.05;
  const layers = [];
  for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
    const cx = c + sx * half;
    const cy = c + sy * half;
    // horizontal arm, vertical arm (rounded ends)
    layers.push({ color: ACCENT, hit: roundRect(S(cx - (sx * arm) / 2), S(cy), L(arm / 2 + th / 2), L(th / 2), L(th / 2)) });
    layers.push({ color: ACCENT, hit: roundRect(S(cx), S(cy - (sy * arm) / 2), L(th / 2), L(arm / 2 + th / 2), L(th / 2)) });
  }
  layers.push({ color: ACCENT, hit: ring(S(c), S(c), L(0.165), L(0.058)) });
  layers.push({ color: CREAM, hit: circle(S(c), S(c), L(0.088)) });
  layers.push({ color: INK, hit: circle(S(c + 0.026), S(c - 0.026), L(0.03)) });
  return layers;
}

function render(size, { maskable, scale, rounded }) {
  const layers = motif(scale);
  const bg = rounded ? roundRect(0.5, 0.5, 0.5, 0.5, 0.22) : () => true;
  const N = 5;
  const px = Buffer.alloc(size * size * 4);
  for (let j = 0; j < size; j++) {
    for (let i = 0; i < size; i++) {
      let r = 0, g = 0, b = 0, a = 0;
      for (let sj = 0; sj < N; sj++) {
        for (let si = 0; si < N; si++) {
          const x = (i + (si + 0.5) / N) / size;
          const y = (j + (sj + 0.5) / N) / size;
          if (!bg(x, y)) continue;
          let col = null;
          for (let k = layers.length - 1; k >= 0; k--) {
            if (layers[k].hit(x, y)) { col = layers[k].color; break; }
          }
          if (!col) {
            const t = Math.min(1, Math.max(0, (x + y) / 2));
            col = BG_A.map((v, idx) => v + (BG_B[idx] - v) * t);
          }
          r += col[0]; g += col[1]; b += col[2]; a += 1;
        }
      }
      const o = (j * size + i) * 4;
      const n = N * N;
      if (a > 0) {
        px[o] = Math.round(r / a);
        px[o + 1] = Math.round(g / a);
        px[o + 2] = Math.round(b / a);
      }
      px[o + 3] = maskable ? 255 : Math.round((a / n) * 255);
    }
  }
  return png(size, size, px);
}

// ---- minimal PNG encoder --------------------------------------------------------------------
const CRC_TABLE = new Uint32Array(256).map((_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buf) {
  let c = 0xffffffff;
  for (const byte of buf) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function png(w, h, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) {
    raw[y * (w * 4 + 1)] = 0;
    rgba.copy(raw, y * (w * 4 + 1) + 1, y * w * 4, (y + 1) * w * 4);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

// ---- SVG (same geometry) --------------------------------------------------------------------
function svg({ rounded }) {
  const hex = (c) => '#' + c.map((v) => v.toString(16).padStart(2, '0')).join('');
  const u = (v) => +(v * 512).toFixed(2);
  const half = 0.3, arm = 0.12, th = 0.05, c = 0.5;
  let paths = '';
  for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
    const cx = c + sx * half;
    const cy = c + sy * half;
    paths += `<path d="M${u(cx - sx * arm)} ${u(cy)}H${u(cx)}V${u(cy - sy * arm)}"/>`;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${hex(BG_A)}"/><stop offset="1" stop-color="${hex(BG_B)}"/></linearGradient></defs>
<rect width="512" height="512" rx="${rounded ? u(0.22) : 0}" fill="url(#g)"/>
<g fill="none" stroke="${hex(ACCENT)}" stroke-width="${u(th)}" stroke-linecap="round" stroke-linejoin="round">${paths}</g>
<circle cx="256" cy="256" r="${u(0.165)}" fill="none" stroke="${hex(ACCENT)}" stroke-width="${u(0.058)}"/>
<circle cx="256" cy="256" r="${u(0.088)}" fill="${hex(CREAM)}"/>
<circle cx="${u(c + 0.026)}" cy="${u(c - 0.026)}" r="${u(0.03)}" fill="${hex(INK)}"/>
</svg>
`;
}

const outputs = [
  ['icons/icon-192.png', 192, { maskable: false, scale: 1, rounded: true }],
  ['icons/icon-512.png', 512, { maskable: false, scale: 1, rounded: true }],
  ['icons/maskable-192.png', 192, { maskable: true, scale: 0.78, rounded: false }],
  ['icons/maskable-512.png', 512, { maskable: true, scale: 0.78, rounded: false }],
  ['icons/apple-touch-icon.png', 180, { maskable: true, scale: 0.86, rounded: false }],
];
for (const [name, size, opts] of outputs) {
  writeFileSync(join(root, name), render(size, opts));
  console.log('wrote', name);
}
writeFileSync(join(root, 'icons/icon.svg'), svg({ rounded: true }));
writeFileSync(join(root, 'favicon.svg'), svg({ rounded: true }));
console.log('wrote icons/icon.svg, favicon.svg');
