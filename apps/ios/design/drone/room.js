// A synthetic LiDAR return per surface sample. All three views use the same world in metres.
function makeRoom() {
  const points = [];
  let seed = 100;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  function sample(x, y, z, c, f = 1) {
    const glow = Math.exp(-((x - 1) ** 2 + (z + 2) ** 2) * 0.32);
    // Diffuse window light and contact shadows on the floor.
    const shadow =
      y < 0.04
        ? 0.34 * Math.exp(-2 * ((x + 0.42) ** 2 + z * z)) +
          0.42 * Math.exp(-4 * (x + 1.91) ** 2) +
          0.24 * Math.exp(-5 * (z + 1.9) ** 2)
        : 0;
    const light = f * (0.85 + 0.12 * rand() + 0.26 * glow - shadow);
    const shade = (n) => Math.min(255, (n & 255) * light) | 0;
    points.push(
      x,
      y,
      z,
      shade(c >> 16) | (shade(c >> 8) << 8) | (shade(c) << 16),
      rand(),
      ((x + 2.6) / 5.2) * 0.94 + rand() * 0.06,
    );
  }
  function box(x, y, z, w, h, d, c, step = 0.019) {
    for (let a = 0; a < 3; a++) {
      const u = [w, h, d][a],
        v = [h, d, w][a],
        k = [d, w, h][a];
      for (let i = 0; i < u; i += step)
        for (let j = 0; j < v; j += step) {
          const s = Math.min(u, i + step * (0.35 + 0.3 * rand())),
            t = Math.min(v, j + step * (0.35 + 0.3 * rand()));
          for (const l of k ? [0, k] : [0]) {
            const b = [s, t, l, s, t];
            sample(
              x + b[(3 - a) % 3],
              y + b[((3 - a) % 3) + 1],
              z + b[((3 - a) % 3) + 2],
              c,
              [0.88, 0.77, l || !k ? 1.08 : 0.68][a],
            );
          }
        }
    }
  }
  const wood = 0xc28959,
    linen = 0xf0d8b0,
    oak = 0x774322,
    iron = 0x302d29;
  // Planks, plaster, a tall bank of windows and oak trim.
  for (let i = 0; i < 26; i++)
    box(-2.6 + i * 0.2, 0, -2.2, 0.2, 0, 4.4, [0xc99972, 0xae805d, 0xdea57b, 0xcd9768][i % 4]);
  box(-2.6, 0, -2.2, 5.2, 2.8, 0, 0xeadbc3);
  box(-2.6, 0, -2.2, 0, 2.8, 4.4, 0xbdada0);
  box(-2.6, 0, -2.18, 5.2, 0.09, 0.04, linen);
  box(-2.59, 0, -2.2, 0.04, 0.09, 4.4, linen);
  box(0.2, 0.35, -2.17, 2.1, 2.21, 0, 0xbde1ef);
  for (let x = 0.2; x < 2.4; x += 0.69) box(x, 0.35, -2.15, 0.045, 2.24, 0.07, iron);
  for (const y of [0.33, 1.97, 2.55]) box(0.18, y, -2.15, 2.15, 0.05, 0.07, iron);
  box(0.11, 0.31, -2.16, 2.29, 0.08, 0.22, linen);
  // Gallery, rug, sofa with cushions and contrast piping, two nesting tables.
  for (const z of [-1.24, -0.36, 0.52]) {
    box(-2.58, 1.29, z, 0.055, 1.05, 0.74, iron);
    box(-2.52, 1.33, z + 0.04, 0.02, 0.97, 0.66, linen);
    box(-2.49, 1.46, z + 0.14, 0.01, 0.71, 0.46, z < -0.5 ? 0xae502f : 0x415a55);
  }
  box(-1.93, 0.02, -1.51, 3.34, 0, 3.1, 0x61747a);
  for (let j = 0; j < 32; j++)
    box(-1.89 + j * 0.103, 0.025, -1.49, 0.019, 0, 3.06, j % 6 ? 0x95a19c : linen);
  box(-2.42, 0.11, -1.48, 0.99, 0.29, 2.97, 0x975432);
  box(-2.43, 0.36, -1.48, 0.24, 0.62, 2.97, 0xb86c40);
  for (let j = 0; j < 3; j++) {
    box(-2.21, 0.39, -1.31 + j * 0.88, 0.83, 0.18, 0.85, 0xd8894a);
    box(-2.22, 0.54, -1.31 + j * 0.88, 0.25, 0.49, 0.85, 0xc6743f);
  }
  for (const z of [-1.51, 1.31]) box(-2.4, 0.36, z, 1, 0.38, 0.19, 0xc97d47);
  box(-2, 0.56, 0.81, 0.3, 0.42, 0.44, linen);
  box(-2, 0.56, -1.21, 0.26, 0.38, 0.51, 0x364e51);
  for (const [x, z, r, h] of [
    [-0.56, 0, 0.6, 0.42],
    [-0.04, 0.64, 0.32, 0.31],
  ]) {
    for (let i = 0; i < 4800; i++) {
      const a = i * Math.PI * (3 - Math.sqrt(5)),
        b = r * Math.sqrt((i + 0.5) / 4800);
      sample(x + b * Math.cos(a), h, z + b * Math.sin(a), wood, 1.2);
      sample(x + r * 0.64 * Math.cos(a), (h * (i % 30)) / 30, z + r * 0.64 * Math.sin(a), oak);
    }
  }
  box(-0.7, 0.43, -0.17, 0.31, 0.04, 0.4, 0x2f4144);
  box(-0.71, 0.47, -0.13, 0.26, 0.04, 0.33, linen);
  // Wall shelving and trailing plants.
  box(-2.1, 0, -2.14, 2.02, 0.7, 0.41, oak);
  box(-2.12, 0.7, -2.14, 2.06, 0.05, 0.45, wood);
  for (let j = 0; j < 14; j++)
    box(-1.96 + j * 0.06, 0.76, -2, 0.05, 0.2 + rand() * 0.16, 0.24, [linen, iron, wood][j % 3]);
  for (let i = 0; i < 52; i++) box(-2.26 + i * 0.043, 1.14, -2.16, 0.016, 1.48, 0.04, wood, 0.019);
  for (const [x, z, h] of [
    [1.84, -1.57, 1.9],
    [2.02, 0.91, 1.12],
    [-1.96, 1.64, 1.5],
  ]) {
    box(x - 0.21, 0.01, z - 0.21, 0.42, 0.43, 0.42, linen);
    for (let j = 0; j < 64; j++) {
      const a = rand() * 6.28,
        r = 0.18 + 0.34 * rand(),
        top = 0.7 + (h - 0.7) * rand();
      for (let i = 0; i < 120; i++) {
        const u = rand(),
          b = r * u,
          side = Math.sin(Math.PI * u) * 0.086 * (rand() * 2 - 1);
        sample(
          x + b * Math.cos(a) - side * Math.sin(a),
          top * u + 0.32 * Math.sin(u * Math.PI),
          z + b * Math.sin(a) + side * Math.cos(a),
          [0x647d42, 0xa3b45b, 0x364f35][j % 3],
        );
      }
    }
  }
  // Close the dollhouse cutaway for the two first-person cameras.
  const cut = points.length;
  box(-2.6, 0, 2.2, 5.2, 2.8, 0, 0xcabfae);
  box(2.6, 0, -2.2, 0, 2.8, 4.4, 0xb9b3a9);
  box(-2.6, 2.8, -2.2, 5.2, 0, 4.4, linen, 0.019);
  box(1.18, 0, 2.14, 1.14, 2.38, 0.045, wood);
  box(1.3, 1.06, 2.09, 0.18, 0.034, 0.075, iron);
  for (let j = 0; j < 5; j++) box(2.5, 0.4, -1.04 + j * 0.43, 0.05, 2, 0.32, j % 2 ? wood : oak);
  for (let i = cut; i < points.length; i += 6) points[i + 5] = -1;
  return new Float32Array(points);
}

function renderRoom(canvas, { yaw, tilt, scale, fill = 1, eye, centre, cx, cy, cloud }) {
  const w = canvas.width,
    h = canvas.height;
  const ctx = canvas.getContext("2d");
  const image = ctx.createImageData(w, h),
    pixels = new Uint32Array(image.data.buffer);
  const zbuf = new Float32Array(w * h).fill(-Infinity);
  const c = Math.cos(yaw),
    s = Math.sin(yaw),
    u = Math.sin(tilt),
    v = Math.cos(tilt);
  const [ox, oy, oz] = eye || centre || [0, 0, 0];
  const points = cloud ?? (renderRoom.points ??= makeRoom());
  for (let i = 0; i < points.length; i += 6) {
    const fraction = points[i + 5];
    if (!eye && fraction < 0) break;
    const x = points[i] - ox,
      y = points[i + 1] - oy,
      z = points[i + 2] - oz;
    const a = x * c - z * s,
      b = z * c + x * s;
    const depth = b * v + y * u;
    if (eye && depth > -0.15) continue;
    const k = eye ? scale / -depth : scale;
    const px = cx + k * a,
      py = cy + k * (b * u - y * v);
    if (px < -120 || py < -120 || px > w + 120 || py > h + 120) continue;
    // Retain the phone scan as a solid, muted underlay beyond the discovery front.
    const pending = fraction > fill;
    const edge = pending && fraction < fill + 0.032;
    let color = points[i + 3];
    if (pending) {
      const grey = (30 + ((color & 255) + ((color >> 8) & 255) + (color >> 16)) * 0.13) | 0;
      color = edge && points[i + 4] < 0.23 ? 0xd6e6eb : grey * 0x010101;
    }
    color |= 0xff000000;
    const n = edge ? 2 : Math.max(3, Math.ceil(k * (eye ? 0.05 : 0.038)));
    const l = Math.floor(px - n / 2),
      top = Math.floor(py - n / 2);
    const end = Math.min(w, l + n),
      bottom = Math.min(h, top + n);
    for (let dy = Math.max(0, top); dy < bottom; dy++) {
      let off = dy * w + Math.max(0, l);
      for (const limit = dy * w + end; off < limit; off++) {
        if (depth > zbuf[off]) {
          zbuf[off] = depth;
          pixels[off] = color;
        }
      }
    }
  }
  ctx.putImageData(image, 0, 0);
  return (x, y, z) => [
    (cx + scale * ((x - ox) * c - (z - oz) * s)) / 2,
    (cy + scale * (((z - oz) * c + (x - ox) * s) * u - (y - oy) * v)) / 2,
  ];
}

globalThis.renderRoom = renderRoom;
