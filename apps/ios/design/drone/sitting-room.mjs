// Offline illustration for the design study. Y up, metres. Bake a cutaway and
// a lens view of the same geometry, with soft shadows from a bank of windows.
import { print } from "./print.mjs";
const { sin, cos, PI, abs, pow, hypot, floor, min, max } = Math,
  tau = 2 * PI;
let seed = 301;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const signed = (x, e) => Math.sign(x) * pow(abs(x), e);
const triangles = [];
function surface(m, n, point, color) {
  let row;
  for (let j = 0; j <= n; j++) {
    const next = [];
    for (let i = 0; i <= m; i++) {
      const p = point(i / m, j / n);
      next.push(p);
      if (i && j)
        triangles.push([row[i - 1], row[i], p, color], [row[i - 1], p, next[i - 1], color]);
    }
    row = next;
  }
}
function block(x, y, z, w, h, d, c) {
  const p = [x, y, z],
    size = [w, h, d];
  const cuts = c === rug || c === wood || c === wall ? 18 : 1;
  for (let i = 0; i < 3; i++)
    for (const side of [-0.5, 0.5])
      surface(
        cuts,
        cuts,
        (u, v) => p.map((t, j) => t + size[j] * [side, u - 0.5, v - 0.5][(j - i + 3) % 3]),
        c,
      );
}
function turned(x, y, z, profile, c) {
  surface(
    56,
    profile.length - 1,
    (u, v) => {
      const [r, h] = profile[Math.round(v * (profile.length - 1))];
      return [x + r * cos(u * tau), y + h, z + r * sin(u * tau)];
    },
    c,
  );
}
function soft(x, y, z, w, h, d, c, e = 0.25, tilt = 0, roll = 0) {
  surface(
    52,
    30,
    (u, v) => {
      const a = u * tau,
        b = (v - 0.5) * PI;
      const X = (w / 2) * signed(cos(a) * cos(b), e),
        Y = (h / 2) * signed(sin(b), e),
        Z = (d / 2) * signed(sin(a) * cos(b), e);
      const ripple = 0.004 * sin(34 * X + 8 * Y) * cos(13 * Z + Y) + 0.003 * cos(31 * Y + 8 * X);
      return [
        x + X * cos(roll) - Y * sin(roll),
        y + Y * cos(tilt) - Z * sin(tilt) + X * sin(roll) + ripple,
        z + Z * cos(tilt) + Y * sin(tilt) + ripple,
      ];
    },
    c,
  );
}
const wall = 0xeadccb,
  cream = 0xfbe9c8,
  wood = 0xb37a4a,
  dark = 0x30271f,
  oak = 0x75482c,
  rug = 0x31565a,
  glass = 0xe6f1f5;
function plant(x, y, z, h) {
  turned(
    x,
    y,
    z,
    [
      [0.13, 0],
      [0.17, 0.28],
      [0.172, 0.32],
      [0.154, 0.32],
      [0.15, 0.29],
      [0, 0.29],
    ],
    0xe4cdb3,
  );
  turned(
    x,
    y,
    z,
    [
      [0.15, 0.3],
      [0, 0.3],
    ],
    dark,
  );
  for (let i = 0; i < 58; i++) {
    const a = i * 2.4,
      t = random(),
      r = (0.35 + 0.32 * t) * random() + 0.08;
    const level = 0.29 + h * (1 - t * 0.8);
    const length = 0.16 + random() * 0.25;
    const tx = x + r * 0.48 * cos(a),
      tz = z + r * 0.48 * sin(a);
    const stem = (u, v) => [
      x + 0.008 * cos(u * tau) + (tx - x) * v,
      y + 0.27 + (level - 0.27) * v,
      z + 0.008 * sin(u * tau) + (tz - z) * v,
    ];
    surface(5, 1, stem, 0x444825);
    surface(
      6,
      10,
      (u, v) => {
        const wide = (u - 0.5) * (0.12 + 0.08 * sin(i * 67) ** 2) * pow(sin(PI * v), 0.64);
        return [
          tx + v * length * cos(a) + wide * sin(a),
          y + level + 0.12 * sin(PI * v) - 0.085 * v + abs(wide) * 0.48,
          tz + v * length * sin(a) - wide * cos(a),
        ];
      },
      [0x45602c, 0x61793a, 0x344b28, 0x899447][i % 4],
    );
  }
}
function room() {
  block(0, -0.045, 0, 5.2, 0.09, 4.4, wood);
  block(-2.63, 1.4, 0, 0.06, 2.8, 4.4, wall);
  block(-0.73, 1.4, -2.23, 3.74, 2.8, 0.06, wall);
  block(1.87, 0.19, -2.23, 1.46, 0.38, 0.06, wall);
  block(1.87, 1.59, -2.24, 1.46, 2.42, 0.06, glass);
  for (let i = 0; i <= 3; i++) block(1.14 + i * 0.48, 1.59, -2.16, 0.038, 2.42, 0.1, dark);
  for (const y of [0.39, 2.12, 2.77]) block(1.87, y, -2.16, 1.46, 0.05, 0.11, dark);
  block(1.85, 0.36, -2.1, 1.53, 0.08, 0.24, cream);
  block(0, 0.06, -2.18, 5.2, 0.12, 0.04, cream);
  block(-2.58, 0.06, 0, 0.04, 0.12, 4.4, cream);
  surface(
    120,
    6,
    (u, v) => [0.88 + 0.44 * u + 0.08 * v, 0.05 + v * 2.73, -2 + 0.067 * sin(u * 43 + v)],
    cream,
  );
  // A pair of framed block prints, with linen mats.
  for (const x of [-1.15, -0.28]) {
    block(x, 1.83, -2.15, 0.76, 1.06, 0.055, dark);
    block(x, 1.83, -2.117, 0.725, 1.025, 0.02, cream);
    block(x, 1.83, -2.102, 0.55, 0.82, 0.018, x < -1 ? 0xc15931 : 0x294748);
  }
  block(-0.26, 0.016, 0.14, 3.45, 0.03, 3.07, rug);
  for (let i = 0; i < 168; i++)
    block(-1.97 + i * 0.0204, 0.012, 1.71 + random() * 0.012, 0.009, 0.012, 0.106, 0xdbc6a5);
  // Camel leather couch, separate welted seats and loose cotton cushions.
  for (const x of [-1.8, 0.54])
    for (const z of [-1.93, -1.2]) block(x, 0.105, z, 0.08, 0.21, 0.08, dark);
  soft(-0.63, 0.24, -1.56, 2.88, 0.25, 1.045, 0x974624, 0.12);
  soft(-0.63, 0.65, -1.99, 2.86, 0.81, 0.23, 0x9e4e29, 0.15, -0.08);
  for (const x of [-1.47, -0.63, 0.21]) {
    soft(x, 0.433, -1.49, 0.838, 0.216, 0.943, 0xde8849, 0.21);
    soft(x, 0.784, -1.794, 0.85, 0.61, 0.304, 0xcb6f36, 0.28, -0.18);
  }
  for (const x of [-1.974, 0.714]) soft(x, 0.495, -1.55, 0.223, 0.498, 1.025, 0xc66934, 0.23);
  soft(-1.58, 0.76, -1.48, 0.52, 0.52, 0.234, 0xf0d6ac, 0.46, -0.24, -0.24);
  soft(-1.32, 0.715, -1.29, 0.46, 0.43, 0.2, 0x244644, 0.45, -0.26, 0.25);
  soft(0.38, 0.744, -1.415, 0.47, 0.49, 0.244, 0xf0d6ac, 0.46, -0.35, 0.35);
  plant(1.93, 0, -1.55, 1.45);
  plant(-2.337, 0, -1.68, 1.38);
  // Reading light, books, ribbed walnut cabinet.
  block(-2.346, 0.31, 0.415, 0.45, 0.52, 2.39, oak);
  block(-2.34, 0.59, 0.42, 0.494, 0.072, 2.46, wood);
  for (let i = 0; i < 68; i++) block(-2.11, 0.313, -0.76 + 0.035 * i, 0.038, 0.5, 0.021, wood);
  let z = -0.53;
  for (let i = 0; i < 16; i++) {
    const w = 0.03 + random() * 0.052,
      h = 0.18 + random() * 0.167;
    block(-2.34, 0.63 + h / 2, z, 0.269, h, w, [cream, dark, 0x8c4924, 0x224441, wall][i % 5]);
    block(-2.204, 0.67, z, 0.005, 0.009, w * 0.82, 0xc9ad82);
    z += w + 0.004;
  }
  turned(
    -2.34,
    0.62,
    1.1,
    [
      [0.13, 0],
      [0.13, 0.04],
      [0.024, 0.05],
      [0.019, 0.38],
      [0.25, 0.39],
      [0.225, 0.48],
      [0.16, 0.54],
      [0, 0.58],
    ],
    0xd67337,
  );
  // Coffee table, ceramic bowl, books with paper edges.
  turned(
    -0.65,
    0,
    -0.045,
    [
      [0.31, 0],
      [0.268, 0.386],
    ],
    oak,
  );
  turned(
    -0.65,
    0.38,
    -0.045,
    [
      [0, 0],
      [0.562, 0],
      [0.572, 0.052],
      [0.555, 0.07],
      [0, 0.07],
    ],
    wood,
  );
  for (let i = 0; i < 2; i++) {
    block(
      -0.801,
      0.478 + i * 0.05,
      -0.01,
      0.295 - i * 0.038,
      0.05,
      0.354 - i * 0.04,
      i ? cream : dark,
    );
    block(-0.797, 0.478 + i * 0.05, -0.006, 0.294 - i * 0.038, 0.033, 0.353 - i * 0.04, 0xe0c5a0);
  }
  turned(
    -0.405,
    0.45,
    -0.155,
    [
      [0.076, 0],
      [0.124, 0.055],
      [0.135, 0.097],
      [0.122, 0.099],
      [0.105, 0.057],
      [0, 0.02],
    ],
    0x68827b,
  );
}
function raster(size, project, store) {
  const depth = new Float32Array(size * size).fill(-100);
  for (const [a, b, c, color] of triangles) {
    const [x, y, z] = project(...a),
      [r, s, t] = project(...b),
      [l, m, n] = project(...c);
    const area = (r - x) * (m - y) - (l - x) * (s - y);
    if (abs(area) < 0.00001) continue;
    const x0 = max(0, Math.ceil(min(x, r, l))),
      x1 = min(size - 1, max(x, r, l));
    const y0 = max(0, Math.ceil(min(y, s, m))),
      y1 = min(size - 1, max(y, s, m));
    for (let j = y0; j <= y1; j++)
      for (let i = x0; i <= x1; i++) {
        const u = ((i - x) * (m - y) - (j - y) * (l - x)) / area;
        const v = ((j - y) * (r - x) - (i - x) * (s - y)) / area;
        if (u < -0.000001 || v < -0.000001 || u + v > 1.000001) continue;
        const k = j * size + i,
          d = z + u * (t - z) + v * (n - z);
        if (depth[k] >= d) continue;
        depth[k] = d;
        if (store) store(k, a, b, c, u, v, color);
      }
  }
  return depth;
}
function texture(c, x, y, z) {
  let grain = (random() - 0.5) * 0.048;
  if (c === wood || c === oak) {
    const board = floor((x + 2.6) * 5);
    const shift = sin(32 * x + 3 * z) + sin(8 * z + x);
    const a = x * 485 + shift * 2;
    grain +=
      0.034 * sin(a) + 0.025 * sin(a * 0.37) + 0.03 * sin(1.84 * a) + 0.022 * sin(x * 46 + z);
    if (y < 0.01)
      grain +=
        0.09 * sin(board * 13.49) -
        (((x + 2.6) * 5) % 1 < 0.018 || abs(sin(z * 1.27 + board * 5)) < 0.009 ? 0.31 : 0);
  }
  if (c === rug) {
    const u = x + 0.26,
      v = z - 0.14;
    const edge = min(1.725 - abs(u), 1.535 - abs(v));
    const d = abs(((u + 2.16) % 0.54) - 0.27) + abs(((v + 2.16) % 0.54) - 0.27);
    if (
      edge < 0.034 ||
      abs(edge - 0.132) < 0.012 ||
      (edge > 0.18 && (abs(d - 0.24) < 0.021 || abs(d - 0.31) < 0.009))
    )
      c = 0xdec69c;
    if (edge > 0.18 && d < 0.065) c = 0xca784a;
    grain += 0.086 * sin(x * 551) + 0.084 * cos(z * 422) + (random() - 0.5) * 0.22;
  }
  if (c === 0xde8849 || c === 0xcb6f36) {
    const u = abs((((x + 1.89) / 0.84) % 1) - 0.5);
    const fold = sin(104 * x + 14 * z + sin(34 * y));
    const seam = c === 0xde8849 ? y - 0.49 : y - 1.015;
    grain += 0.02 * fold * pow(u * 2, 4) + 0.019 * sin(x * 13 + y * 9 + z * 11);
    if (abs(seam + 0.005 * fold) < 0.005) grain -= 0.14;
    grain -= 0.065 * pow(min(1, u * 2), 8);
  }
  if (c === 0xf0d6ac) grain += 0.095 * sin(122 * (x + y * 0.34)) + 0.095 * (random() - 0.5);
  if (c === 0xc15931 || c === 0x294748) {
    const u = x + (x < -1 ? 1.15 : 0.28),
      v = y - 1.83;
    if (hypot(u - 0.04, v - 0.132) < 0.142) c = 0xfdda9e;
    if (v < 0.075 * sin(10 * u + (c % 4)) - 0.11) c = 0x8d3c23;
    if (v < -0.23 + 0.108 * sin(7 * u)) c = 0x203e3f;
  }
  return [c, grain];
}
function render(size, lens) {
  const length = size * size;
  const [X, Y, Z, light] = Array.from({ length: 4 }, () => new Float32Array(length));
  const colors = new Uint32Array(length);
  const scale = size / 7.2;
  function project(x, y, z) {
    if (lens) {
      const ahead = 0.96 * (1.02 - z) + 0.28 * (0.72 - x);
      const d = max(0.22, 0.98 * ahead - 0.19 * (y - 1.32));
      return [
        size * (0.48 + (0.61 * (0.96 * (x - 0.72) + 0.28 * (1.02 - z))) / d),
        size * (0.5 - (0.586 * (y - 1.32 + 0.19 * ahead)) / d),
        -d,
      ];
    }
    return [
      size * 0.5 + scale * (0.85 * x - 0.527 * z),
      size * 0.5 + scale * (1.05 + 0.63 * (0.527 * x + 0.85 * z) - 0.777 * y),
      0.777 * (0.527 * x + 0.85 * z) + 0.63 * y,
    ];
  }
  raster(size, project, (k, a, b, c, u, v, color) => {
    X[k] = a[0] + (b[0] - a[0]) * u + (c[0] - a[0]) * v;
    Y[k] = a[1] + (b[1] - a[1]) * u + (c[1] - a[1]) * v;
    Z[k] = a[2] + (b[2] - a[2]) * u + (c[2] - a[2]) * v;
    colors[k] = color;
  });
  // Accumulate sky visibility and raking light on the visible samples only.
  for (let i = 0; i < 36; i++) {
    const sun = i >= 32;
    const dx = sun ? 1.22 + i * 0.001 : sin(i * 2.4) * 1.55,
      dz = sun ? -0.67 : cos(i * 2.4) * 1.55;
    const s = 720;
    const shadow = raster(s, (x, y, z) => [
      (x - y * dx) * 60 + s / 2,
      (z - y * dz) * 60 + s / 2,
      y,
    ]);
    for (let k = 0; k < length; k++) {
      if (!colors[k]) continue;
      const a = Math.round((X[k] - Y[k] * dx) * 60 + s / 2),
        b = Math.round((Z[k] - Y[k] * dz) * 60 + s / 2);
      if (shadow[a + s * b] > Y[k] + 0.017) continue;
      const bar = Z[k] - 0.55 * (2.6 - X[k]);
      if (
        sun &&
        (bar < -1.92 ||
          bar > 1.22 ||
          abs(sin((bar + 1.92) * 3.1)) < 0.095 ||
          Y[k] + (2.6 - X[k]) / dx > 2.7)
      )
        continue;
      light[k] += sun ? 0.081 : 0.021;
    }
  }
  const pixels = Buffer.alloc(length * 4),
    early = Buffer.alloc(length * 4);
  for (let k = 0; k < length; k++) {
    if (!colors[k]) continue;
    const x = X[k],
      y = Y[k],
      z = Z[k];
    const [c, grain] = texture(colors[k], x, y, z);
    const glow = max(0, min(1, (x + 2.6) / 5.2));
    const shade = 0.324 + light[k] + glow * 0.116;
    const east = floor((k % size) / 18),
      south = floor(k / size / 16);
    const noise =
      0.105 * sin(7 * z + y * 3) +
      0.08 * cos(y * 9 + z * 5) +
      0.063 * sin(19 * z - 12 * y) +
      0.072 * sin(731 * east + 51 * south) +
      random() * 0.06;
    const edge = x + 0.12 * z + noise + (c === glass ? 0.38 : 0);
    const u = ((k % size) / size) * 57,
      v = (floor(k / size) / size) * 54;
    const wire =
      min(abs(sin(PI * (u + v * 0.48))), abs(sin(PI * (u - v * 0.7))), abs(sin(PI * v))) < 0.068;
    const grey =
      75 + light[k] * 58 + 10 * sin(floor(u + v * 0.48) * 8 + floor(v) * 5) + (wire ? 23 : 0);
    for (let j = 0; j < 3; j++) {
      const toned = c === glass ? 247 : ((c >> (16 - j * 8)) & 255) * (shade + grain);
      const value = max(0, min(255, toned)),
        mesh = grey + [0, 6, 9][j];
      pixels[4 * k + j] = lens || edge < 0.895 ? value : mesh;
      early[4 * k + j] = edge < -0.25 ? value : mesh;
    }
    pixels[4 * k + 3] = early[4 * k + 3] = 255;
  }
  return { pixels, early };
}
export async function bake() {
  room();
  const save = (name, size, data) =>
    print(new URL(name + ".png", import.meta.url), size, size, data);
  const { pixels, early } = render(1584, false);
  await save("cutaway", 1584, pixels);
  await save("partial", 1584, early);
  // The side wall is cut away only for the observer.
  block(2.63, 1.4, 0, 0.06, 2.8, 4.4, wall);
  await save("lens", 864, render(864, true).pixels);
}

// Geometry and depth pass shared with the full-screen study.
export { room, block, raster, texture, wood, oak, rug, wall, glass, random };
