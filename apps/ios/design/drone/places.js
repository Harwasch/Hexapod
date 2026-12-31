// The same 5.2-unit stage as Spin. Coordinates in the review model use metres.
function makePlace(kind) {
  const data = [];
  let seed = 89;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const property = kind === "property";
  const height = (z) => (property ? -0.105 * z : 0);
  function dot(x, y, z, c, light) {
    const channel = (n) => Math.min(255, (n & 255) * light) | 0;
    data.push(
      x,
      y + height(z),
      z,
      channel(c >> 16) | (channel(c >> 8) << 8) | (channel(c) << 16),
      random(),
      Math.max(0, (0.94 * (x + 2.6)) / 5.2 + 0.06 * random()),
    );
  }
  // Sample both faces of each board. Smaller pitches keep rails and roof seams intact.
  function box(x, y, z, w, h, d, c, step = 0.017) {
    const size = [w, h, d];
    for (let axis = 0; axis < 3; axis++) {
      const u = size[axis],
        v = size[(axis + 1) % 3],
        k = size[(axis + 2) % 3];
      for (let i = 0; i < u; i += step)
        for (let j = 0; j < v; j += step) {
          const a = Math.min(u, i + step * 0.5),
            b = Math.min(v, j + step * 0.5);
          for (const side of k ? [0, k] : [0]) {
            const arr = [a, b, side, a, b],
              n = (3 - axis) % 3;
            dot(
              x + arr[n],
              y + arr[n + 1],
              z + arr[n + 2],
              c,
              [0.86, 0.68, 1.06][axis] * (0.96 + 0.08 * random()),
            );
          }
        }
    }
  }
  const linen = 0xf6e9cc,
    charcoal = 0x393d40,
    steel = 0x798987,
    oak = 0x8f6544;
  if (property) {
    const trees = [
      [-2.2, -1.95, 0.35],
      [-1.72, -1.9, 0.26],
      [-1.3, -2.12, 0.28],
      [-0.46, -1.96, 0.36],
      [0.17, -2.06, 0.25],
      [1.85, -1.97, 0.29],
      [2.2, -1.55, 0.23],
      [-2.16, -0.61, 0.27],
      [-1.8, -0.25, 0.22],
      [-2.18, 0.35, 0.33],
      [0.12, -0.47, 0.27],
      [0.46, -0.32, 0.19],
      [1.69, -0.18, 0.26],
      [-1.88, 1.45, 0.31],
      [-1.45, 1.82, 0.28],
      [-0.75, 1.62, 0.23],
      [0.68, 1.73, 0.29],
      [1.16, 1.55, 0.24],
      [1.55, 1.76, 0.29],
      [1.98, 1.34, 0.22],
    ];
    const buildings = [
      [-1.12, 0.66, 1.05, 0.69, 0.34, linen, 0x51616a],
      [1.18, -1.23, 1.24, 0.78, 0.46, 0xbc5139, 0x443e3c],
      [-1.22, -1.05, 0.99, 0.59, 0.39, 0xb04e32, 0x68574a],
    ];
    // Striped pasture, a winding gravel drive and afternoon shadows.
    for (let i = 0; i < 325; i++)
      for (let j = 0; j < 305; j++) {
        const x = -2.6 + i * 0.016,
          z = -2.44 + j * 0.016;
        const road = 0.22 + 0.26 * Math.sin(z * 2.4);
        const drive =
          (Math.abs(x - road) < 0.126 && z > -0.61) ||
          (Math.abs(z + 0.6) < 0.12 && x > -1.32 && x < 1.34) ||
          (Math.abs(z - 1.14) < 0.11 && x > -1.24 && x < 0.4);
        let sun =
          1 + 0.075 * Math.sin(x * 4 + z) + 0.045 * Math.cos(z * 8) + 0.14 * (random() - 0.5);
        for (const [tx, tz, r] of trees)
          if ((x - tx - 0.18) ** 2 + (z - tz - 0.11) ** 2 < r * r * 1.3) sun *= 0.62;
        for (const [bx, bz, w, d] of buildings)
          if (Math.abs(x - bx - 0.1) < w * 0.62 && Math.abs(z - bz - 0.05) < d * 0.63) sun *= 0.71;
        dot(
          x,
          0,
          z,
          drive ? 0xe2ca9d : Math.floor((x + 0.23 * z) * 5) % 2 ? 0x84905a : 0x929958,
          sun,
        );
      }
    box(-2.61, -0.228, -2.45, 5.22, 0.205, 4.89, 0x785539);
    function crown(x, y, z, r, c) {
      for (let i = 0; i < r * r * 42000; i++) {
        const a = random() * 6.283,
          b = 2 * random() - 1;
        const size = (0.86 + 0.19 * random()) * r;
        const q = size * Math.sqrt(1 - b * b);
        dot(
          x + q * Math.cos(a),
          y + size * b * 1.18,
          z + q * Math.sin(a),
          c,
          0.8 + 0.27 * b - 0.18 * Math.cos(a) + 0.14 * random(),
        );
      }
    }
    trees.forEach(([x, z, r], i) => {
      box(x - 0.026, 0, z - 0.026, 0.052, r * 1.9, 0.052, oak);
      for (let j = 0; j < 5; j++)
        crown(
          x + Math.cos(j * 2.4) * 0.44 * r,
          r * (1.65 + 0.14 * j),
          z + Math.sin(j * 2.4) * 0.44 * r,
          r * 0.65,
          [0x647f39, 0x53723d, 0x8e9b39, 0x375d43, 0xb9a33d][i % 5],
        );
    });
    for (const [x, z, w, d, h, wall, roof] of buildings) {
      const left = x - w / 2,
        front = z + d / 2;
      box(left, 0, z - d / 2, w, h, d, wall);
      for (let u = 0; u < w; u += 0.063)
        box(left + u, 0.03, front, 0.009, h - 0.04, 0.007, wall === linen ? 0xcac2ad : 0x853629);
      for (let u = -0.5; u <= 0.5; u += 0.98) box(x + u * w, 0, front, 0.027, h, 0.019, linen);
      const dw = wall === linen ? 0.16 : 0.38;
      box(x - dw / 2, 0, front + 0.011, dw, h * 0.83, 0.03, linen);
      box(
        x - dw / 2 + 0.022,
        0,
        front + 0.04,
        dw - 0.044,
        h * 0.77,
        0.006,
        wall === linen ? 0x453829 : 0x702f24,
      );
      for (const side of [-1, 1]) {
        for (const f of [0.28, 0.39]) {
          box(x + side * w * f - 0.045, h * 0.38, front + 0.017, 0.09, 0.137, 0.014, linen);
          box(x + side * w * f - 0.034, h * 0.41, front + 0.031, 0.068, 0.11, 0.01, 0x344c53);
        }
        for (let u = 0; u < d / 2 + 0.046; u += 0.014) {
          const rise = (d / 2 - u) * 0.63;
          if (rise > 0)
            for (const end of [left, left + w]) box(end, h, z + side * u, 0.01, rise, 0.013, wall);
          box(
            left - 0.055,
            h + rise,
            z + side * u,
            w + 0.11,
            0.022,
            0.014,
            side === 1 ? roof : steel,
          );
        }
      }
      box(left - 0.06, h + d * 0.315, z - 0.02, w + 0.12, 0.034, 0.04, steel);
      if (wall === linen) {
        box(x - 0.38, 0.02, front + 0.064, 0.76, 0.035, 0.16, oak);
        box(x + 0.29, h + 0.06, z - 0.14, 0.095, 0.28, 0.11, 0x9b6849);
        box(x + 0.27, h + 0.34, z - 0.16, 0.135, 0.04, 0.15, linen);
      } else {
        box(x - 0.075, h + d * 0.315, z - 0.075, 0.15, 0.11, 0.15, linen);
        box(x - 0.09, h + d * 0.315 + 0.11, z - 0.09, 0.18, 0.035, 0.18, charcoal);
      }
    }
    for (const z of [-2.32, 2.28]) {
      for (let x = -2.42; x < 2.55; x += 0.3) box(x, 0, z, 0.029, 0.122, 0.024, oak);
      for (const y of [0.055, 0.106]) box(-2.43, y, z, 4.9, 0.015, 0.021, linen);
    }
    for (const x of [-2.18, -0.63, 0.91, 2.18]) {
      box(x, 0, 2.06, 0.031, 0.54, 0.031, oak);
      box(x - 0.035, 0.5, 1.965, 0.105, 0.031, 0.2, charcoal);
    }
    for (let x = -2.18; x < 2.18; x += 0.009)
      for (const z of [1.989, 2.14])
        dot(x, 0.518 - 0.062 * Math.abs(Math.sin(((x + 2.18) * Math.PI) / 1.54)), z, 0x262320, 1);
  } else {
    const yellow = 0xffc34d,
      navy = 0x395773;
    for (let i = 0; i < 13; i++)
      for (let j = 0; j < 8; j++)
        box(
          -2.6 + i * 0.4,
          0,
          -1.56 + j * 0.39,
          0.399,
          0,
          0.389,
          [0x929892, 0x969b96, 0x9fa39a][(i + j) % 3],
        );
    box(-2.6, -0.09, -1.56, 5.2, 0.08, 3.12, 0x494e4e);
    box(-2.6, 0, -1.56, 5.2, 0.62, 0.045, 0xbac3bc);
    box(-2.6, 0, -1.56, 0.035, 0.62, 3.12, steel);
    for (let i = 0; i < 10; i++) {
      const x = i * 0.51 - 2.55;
      box(x, 0.31, -1.509, 0.45, 0.255, 0.015, 0xcde5e5);
      box(x + 0.21, 0.31, -1.49, 0.023, 0.255, 0.015, steel);
      box(x, 0, -1.48, 0.055, 0.65, 0.08, navy);
    }
    for (const z of [-0.19, 0.29]) box(-2.54, 0.011, z, 5.07, 0, 0.032, yellow);
    for (const x of [-0.44, 0.17]) box(x, 0.012, -1.52, 0.034, 0, 3.06, yellow);
    for (let i = 0; i < 7; i++) box(-0.42, 0.014, -0.17 + i * 0.062, 0.56, 0, 0.032, linen);
    for (const x of [-2.37, -1.7, -1.03]) {
      for (const z of [-1.34, -0.94, -0.54]) {
        for (const y of [0.065, 0.245, 0.425]) {
          box(x, y, z, 0.42, 0.035, 0.31, 0xe18a36);
          for (const u of [0, 0.2]) {
            if (random() < 0.1) continue;
            box(
              x + u + 0.03,
              y + 0.033,
              z + 0.02,
              0.157,
              0.138,
              0.26,
              random() < 0.75 ? 0xc49965 : 0x5d8c98,
            );
            box(x + u + 0.095, y + 0.17, z + 0.02, 0.025, 0.006, 0.26, linen);
          }
        }
        for (const u of [0, 0.397])
          for (const v of [0, 0.29]) box(x + u, 0, z + v, 0.023, 0.65, 0.023, navy);
      }
    }
    for (const z of [-1.31, -0.78, 0.52, 1.01]) {
      box(0.43, 0.04, z, 1.94, 0.115, 0.32, charcoal);
      for (let j = 0; j < 35; j++)
        box(0.45 + j * 0.054, 0.155, z + 0.016, 0.033, 0.022, 0.29, steel);
      for (const x of [0.48, 1.33, 2.03]) {
        box(x, 0.15, z, 0.25, 0.19, 0.32, 0x35797f);
        box(x + 0.022, 0.34, z + 0.04, 0.22, 0.058, 0.24, linen);
        box(x + 0.043, 0.22, z + 0.32, 0.164, 0.064, 0.014, charcoal);
      }
    }
    for (const x of [-2.33, -1.62, -0.96])
      for (const z of [0.5, 1]) {
        box(x, 0, z, 0.42, 0.055, 0.32, oak);
        box(x + 0.024, 0.055, z + 0.02, 0.37, 0.19, 0.28, 0xb58050);
        box(x + 0.19, 0.245, z + 0.02, 0.024, 0.01, 0.28, linen);
      }
    for (const x of [-2.53, 0.32, 2.46]) {
      for (const z of [-1.4, 1.41]) box(x, 0, z, 0.064, 0.73, 0.07, navy);
      box(x, 0.686, -1.42, 0.07, 0.062, 2.93, 0x687781);
    }
    for (const z of [-0.38, -0.29]) box(-2.5, 0.74, z, 4.98, 0.062, 0.058, yellow);
    box(1, 0.66, -0.44, 0.26, 0.158, 0.25, 0xbe632e);
  }
  return new Float32Array(data);
}
globalThis.makePlace = makePlace;
