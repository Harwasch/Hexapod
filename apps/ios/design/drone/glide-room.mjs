// A second lighting pass on the study's metre-scale furniture. No runtime renderer.
import { writeFile } from "node:fs/promises";
import {
  room,
  block,
  raster,
  texture,
  wood,
  oak,
  rug,
  wall,
  glass,
  random,
} from "./sitting-room.mjs";
import { createRequire } from "node:module";
const test = createRequire(
  import.meta.resolve("../../../web/node_modules/@playwright/test/index.mjs"),
);
const { jpegjs } = createRequire(test.resolve("playwright"))("playwright-core/lib/utilsBundle");
const { max, min, sin, cos, abs, hypot, floor } = Math;
const unit = (x) => max(0, min(1, x));

function material(c, x, y, z) {
  if (c === rug) {
    const u = x + 0.26,
      v = z - 0.14,
      rim = min(1.725 - abs(u), 1.535 - abs(v));
    const stripe = abs(sin(12 * u + 0.1 * sin(v * 18))) + 0.8 * abs(cos(12 * v));
    const faded = stripe < 0.45 || rim < 0.06 || abs(rim - 0.12) < 0.016;
    return [
      faded ? 0xbab295 : 0x385a5f,
      0.055 * sin(285 * x) + 0.06 * cos(z * 246) + 0.2 * (random() - 0.5) + 0.045 * sin(30 * v),
    ];
  }
  if (c === 0xde8849 || c === 0xcb6f36 || c === 0xc66934) {
    const crease = abs(sin(((x + 1.89) * Math.PI) / 0.84));
    return [
      c === 0xde8849 ? 0xc8804e : 0xba6c3d,
      0.04 * (random() - 0.5) +
        0.024 * sin(16 * x + z * 12 + 4 * y) +
        (0.05 * sin(127 * x + z * 37) - 0.09) * (1 - crease) ** 5,
    ];
  }
  if (c === 0xf0d6ac || c === 0x244644)
    return [c, 0.028 * sin(157 * x + 51 * y) + 0.14 * (random() - 0.5)];
  if (c === wood || c === oak) {
    const board = floor(5 * x),
      a = x * 368 + sin(35 * x + 3 * z) + sin(z * 8);
    const joint =
      y < 0.01 && (abs(sin(x * 5 * Math.PI)) < 0.052 || abs(sin(z * 1.3 + board * 5)) < 0.009);
    return [
      c,
      0.037 * sin(a) +
        0.042 * sin(0.33 * a) +
        0.04 * (random() - 0.5) +
        (y < 0.01 ? 0.064 * sin(board * 1.794) : 0) -
        (joint ? 0.18 : 0),
    ];
  }
  return texture(c, x, y, z);
}
async function render(size, lens) {
  const length = size * size;
  const [X, Y, Z, sky, sun] = Array.from({ length: 5 }, () => new Float32Array(length));
  const colors = new Uint32Array(length);
  function project(x, y, z) {
    if (lens) {
      const ahead = 0.96 * (1.02 - z) + 0.28 * (0.72 - x),
        d = max(0.16, 0.98 * ahead - 0.19 * (y - 1.32));
      return [
        size * (0.5 + (0.58 * (0.96 * (x - 0.72) + 0.28 * (1.02 - z))) / d),
        size * (0.5 - (0.58 * (y - 1.32 + 0.19 * ahead)) / d),
        -d,
      ];
    }
    return [
      size * (0.5 + (0.85 * x - 0.527 * z) / 10.6),
      size * (0.5 + (-0.15 + 0.63 * (0.527 * x + 0.85 * z) - 0.777 * y) / 10.6),
      0.777 * (0.527 * x + 0.85 * z) + 0.63 * y,
    ];
  }
  raster(size, project, (k, a, b, c, u, v, color) => {
    X[k] = a[0] + (b[0] - a[0]) * u + (c[0] - a[0]) * v;
    Y[k] = a[1] + (b[1] - a[1]) * u + (c[1] - a[1]) * v;
    Z[k] = a[2] + (b[2] - a[2]) * u + (c[2] - a[2]) * v;
    colors[k] = color;
  });
  // A broad sky dome and low sunlight through three panes. Sample the
  // finite width of the sun so that shadows soften away from contact.
  for (let i = 0; i < 30; i++) {
    const direct = i >= 22,
      angle = i * 2.4,
      radius = 0.38 + (2 * (i % 7)) / 6;
    const dx = direct ? 2.18 + 0.056 * cos(angle) : radius * sin(angle);
    const dz = direct ? 0.49 + 0.048 * sin(angle) : radius * cos(angle);
    const s = 840;
    const map = raster(s, (x, y, z) => [(x - y * dx) * 69 + 420, (z - y * dz) * 69 + 420, y]);
    for (let k = 0; k < length; k++) {
      const x = X[k],
        y = Y[k],
        z = Z[k];
      const u = Math.round((x - y * dx) * 69 + 420),
        v = Math.round((z - y * dz) * 69 + 420);
      if (u >= 0 && u < s && v >= 0 && v < s && map[v * s + u] > y + 0.022) continue;
      if (direct) {
        const across = 2.6 - x,
          bar = z + (dz * across) / dx;
        if (
          across > 0 &&
          bar > -1.98 &&
          bar < 1.64 &&
          abs(sin((bar + 1.98) * 2.6)) > 0.092 &&
          y + across / dx < 2.68
        )
          sun[k] += 1 / 8;
      } else sky[k] += 1 / 22;
    }
  }
  const data = Buffer.alloc(length * 4);
  for (let k = 0; k < length; k++) {
    const x = X[k],
      y = Y[k],
      z = Z[k],
      i = k % size,
      j = floor(k / size);
    const [c, grain] = material(colors[k], x, y, z);
    // Recover local normals from neighbouring surface samples.
    const a = k + (i === size - 1 ? -1 : 1),
      b = k + (j === size - 1 ? -size : size);
    const ax = X[a] - x,
      ay = Y[a] - y,
      az = Z[a] - z,
      bx = X[b] - x,
      by = Y[b] - y,
      bz = Z[b] - z;
    const nx = ay * bz - az * by,
      ny = az * bx - ax * bz,
      nz = ax * by - ay * bx;
    const len = hypot(nx, ny, nz) || 1;
    const facing = unit((-0.81 * nx - 0.46 * ny + 0.31 * nz) / len);
    let ambient = 0;
    for (const q of [-2, 0, 2])
      for (const r of [-2, 0, 2]) {
        const idx = k + q + r * size;
        ambient += abs(Y[idx] - y) < 0.08 ? sky[idx] : sky[k];
      }
    const glow = unit((x + 2.8) / 5.4);
    const shade = 0.31 + ambient * 0.058 + 0.16 * glow + 0.095 * facing + 0.06 * unit(-ny / len);
    const direct = sun[k] * facing;
    const noise =
      0.12 * sin(7 * z + 3 * y) +
      0.077 * cos(y * 9 + z * 5) +
      0.043 * sin(18 * z - 12 * y) +
      0.05 * sin(731 * floor(i / 13) + 51 * floor(j / 11)) +
      random() * 0.065;
    const scanned = lens || x + 0.19 * z + noise < 1.04;
    const u = i / 21,
      v = j / 17;
    const facet = sin(8 * floor(u + v * 0.5) + 5 * floor(v) + 3 * floor(u - v * 0.5));
    const grey = 24 + shade * 102 + facet * 6 + 9 * direct;
    for (let p = 0; p < 3; p++) {
      const tint = [1.02, 1, 0.97][p],
        channel = (c >> (16 - 8 * p)) & 255;
      const diffuse = channel * (shade * tint + grain);
      const value =
        c === glass
          ? 247
          : diffuse + (channel * 0.47 + 25) * direct * [1, 0.89, 0.74][p] + (p + 1) * 3;
      data[4 * k + p] = min(255, max(0, scanned ? value : grey + [0, 6, 10][p]));
    }
    data[4 * k + 3] = 255;
  }
  const name = lens ? "glide-camera.jpg" : "glide-room.jpg";
  await writeFile(
    new URL(name, import.meta.url),
    jpegjs.encode({ width: size, height: size, data }, 84).data,
  );
}
room();
// Continue the boards and plaster beyond the edges of the dollhouse.
block(0, -0.07, 4, 22, 0.11, 13, wood);
block(0, 2, -2.32, 16, 4, 0.06, wall);
block(-2.73, 2, 2, 0.06, 4, 9, wall);
await render(1800, false);
block(2.63, 1.4, 0, 0.06, 2.8, 4.4, wall);
await render(1080, true);
