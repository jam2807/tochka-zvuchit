#!/usr/bin/env node
// Generates PWA / Media Session icons for «Точка Звучит» without any dependencies.
// The mark: brand-blue rounded square with the two "stereo" dots (white + lime).
import { deflateSync } from 'node:zlib';
import { writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC = resolve(ROOT, 'public');

function crc32(buf) {
  let c;
  const table = crc32.table || (crc32.table = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      t[n] = c >>> 0;
    }
    return t;
  })());
  let crc = 0xffffffff;
  for (let i = 0; i < buf.length; i++) crc = table[(crc ^ buf[i]) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crcBuf]);
}

function encodePng(width, height, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;
  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (stride + 1)] = 0;
    rgba.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function clamp01(v) {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

function roundedRectSdf(x, y, cx, cy, halfW, halfH, r) {
  const qx = Math.abs(x - cx) - (halfW - r);
  const qy = Math.abs(y - cy) - (halfH - r);
  const ax = Math.max(qx, 0);
  const ay = Math.max(qy, 0);
  return Math.sqrt(ax * ax + ay * ay) + Math.min(Math.max(qx, qy), 0) - r;
}

// Returns [r,g,b,a] in 0..1 for a point in unit icon coordinates (0..1).
function sample(u, v) {
  // Rounded square background with a soft vertical gradient.
  const sdf = roundedRectSdf(u, v, 0.5, 0.5, 0.47, 0.47, 0.225);
  const bgAlpha = clamp01(0.5 - sdf / 0.004);
  if (bgAlpha <= 0) return [0, 0, 0, 0];
  const t = clamp01(0.75 * v + 0.25 * u);
  let r = lerp(10 / 255, 0 / 255, t);
  let g = lerp(59 / 255, 38 / 255, t);
  let b = lerp(1, 198 / 255, t);

  // Soft glow behind the dots.
  const glow = (cx, cy, rad, strength) => {
    const d = Math.hypot(u - cx, v - cy);
    return strength * Math.exp(-(d * d) / (rad * rad));
  };
  const gl1 = glow(0.385, 0.43, 0.28, 0.20);
  r = lerp(r, 0.55, gl1 * 0.5);
  g = lerp(g, 0.66, gl1 * 0.5);
  b = lerp(b, 1, gl1 * 0.5);

  // Subtle sound-wave arc lines on the right edge.
  const waveAlpha = (() => {
    const cx = 0.98;
    const cy = 0.5;
    const d = Math.hypot(u - cx, v - cy);
    let a = 0;
    for (const [rad, w] of [[0.58, 0.008], [0.70, 0.007], [0.82, 0.006]]) {
      const line = clamp01(1 - Math.abs(d - rad) / w);
      if (v > 0.26 && v < 0.74) a = Math.max(a, line * 0.16);
    }
    return a;
  })();
  r = lerp(r, 1, waveAlpha);
  g = lerp(g, 1, waveAlpha);
  b = lerp(b, 1, waveAlpha);

  // White dot (left/top of the stereo pair).
  {
    const d = Math.hypot(u - 0.385, v - 0.43);
    const rad = 0.178;
    const a = clamp01((rad - d) / 0.004 + 0.5);
    if (a > 0) {
      r = lerp(r, 0.965, a);
      g = lerp(g, 0.973, a);
      b = lerp(b, 1, a);
    }
  }
  // Lime dot (right/bottom).
  {
    const d = Math.hypot(u - 0.635, v - 0.605);
    const rad = 0.137;
    const a = clamp01((rad - d) / 0.004 + 0.5);
    if (a > 0) {
      // darker blue rim for separation
      r = lerp(r, 200 / 255, a);
      g = lerp(g, 1, a);
      b = lerp(b, 61 / 255, a);
    }
  }
  // fine inner border
  const rim = clamp01(1 - Math.abs(sdf + 0.006) / 0.006) * 0.12;
  r = lerp(r, 1, rim);
  g = lerp(g, 1, rim);
  b = lerp(b, 1, rim);

  return [r, g, b, bgAlpha];
}

function renderIcon(size) {
  const out = Buffer.alloc(size * size * 4);
  const SS = 3; // 3x3 supersampling
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      let r = 0, g = 0, b = 0, a = 0;
      for (let sy = 0; sy < SS; sy++) {
        for (let sx = 0; sx < SS; sx++) {
          const u = (x + (sx + 0.5) / SS) / size;
          const v = (y + (sy + 0.5) / SS) / size;
          const [pr, pg, pb, pa] = sample(u, v);
          r += pr * pa;
          g += pg * pa;
          b += pb * pa;
          a += pa;
        }
      }
      const n = SS * SS;
      const alpha = a / n;
      const idx = (y * size + x) * 4;
      out[idx] = Math.round(clamp01(alpha > 0 ? r / a : 0) * 255);
      out[idx + 1] = Math.round(clamp01(alpha > 0 ? g / a : 0) * 255);
      out[idx + 2] = Math.round(clamp01(alpha > 0 ? b / a : 0) * 255);
      out[idx + 3] = Math.round(clamp01(alpha) * 255);
    }
  }
  return out;
}

mkdirSync(PUBLIC, { recursive: true });
for (const [name, size] of [['icon-512.png', 512], ['icon-192.png', 192], ['apple-touch-icon.png', 180]]) {
  const png = encodePng(size, size, renderIcon(size));
  writeFileSync(resolve(PUBLIC, name), png);
  console.log(`wrote public/${name} (${png.length} bytes)`);
}

const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="0.4" y2="1">
      <stop offset="0" stop-color="#0A3BFF"/>
      <stop offset="1" stop-color="#0026C6"/>
    </linearGradient>
  </defs>
  <rect x="2" y="2" width="60" height="60" rx="15" fill="url(#g)"/>
  <circle cx="25" cy="27" r="11.5" fill="#F7F8FF"/>
  <circle cx="40.5" cy="38.5" r="8.8" fill="#C8FF3D"/>
</svg>
`;
writeFileSync(resolve(PUBLIC, 'favicon.svg'), svg);
console.log('wrote public/favicon.svg');
