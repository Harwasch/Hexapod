// A 13 m reach. Positions used by the page are scaled by k.
(function () {
  "use strict";
  const P = window.Place,
    { path } = P,
    k = 5 / 13;
  const camera = (n, eye, to) => ({
    n,
    eye,
    to,
    fov: 1.28,
    asp: 1.5,
    under: [
      [174, 199, 211],
      [42, 47, 71],
    ],
  });
  const flat = ["rug", "section", "water", "stones", "fringe", "sedges"];
  const keep = Array.from({ length: 8 }, (_, i) => "keep_0" + (i + 1));
  P.define({
    name: "creek",
    dir: "creek/",
    k,
    days: ["2024", "2025", "Today"],
    lamp: [2.7, 1.6, 1.9],
    sun: [1.12, 0.38],
    eyes: [
      camera("Bank camera", [0.27, 0.35, 1.53], [2.56, 2.45, 0.28]),
      camera("Bend camera", [4.71, 2.23, 1.41], [1.86, 2.31, 0.18]),
    ],
    sense: [{ at: [1.4, 1.49, 0.07] }, { at: [4.71, 2.23, 0.82] }, { at: [0.27, 0.35, 0.91] }],
    read(t, e) {
      return [
        (35.3 + 0.5 * e + 0.06 * Math.sin(0.3 * t)).toFixed(1) + "% moisture",
        (65.1 - 7 * e + 0.1 * Math.sin(t * 0.4)).toFixed(1) + " °F",
        (4.1 - 1.9 * e + 0.56 * Math.cos(t)).toFixed(1) + " mph",
      ];
    },
    walk: {
      eye: path([
        [4.18, 0.68, 0.65],
        [3.1, 0.68, 0.63],
        [2.2, 0.72, 0.64],
        [1.36, 0.64, 0.61],
        [1.43, 0.88, 0.62],
        [2.46, 0.6, 0.61],
        [3.36, 0.73, 0.64],
        [4.2, 1.26, 0.64],
      ]),
      to: path([
        [3.68, 2.58, 0.04],
        [2.37, 3, 0.21],
        [1.08, 3.11, 0.74],
        [0.38, 1.96, 0.11],
        [1.1, 2.26, 0],
        [2, 3.91, 1.26],
        [2.9, 2.06, 0.12],
        [3.79, 3.4, 0.65],
      ]),
    },
    close: {
      x: [1.62, 3.42],
      z: [0.82, -0.13],
      y: 2.34,
      stand: 0.84,
      az: 0.35,
      el: 0.41,
      d: 3.4,
      to: [2.5, 2.33, 0.81],
      full: [2.44, 2.3, 0.08],
    },
    four: { az: 0.55, el: 0.48, d: 7.9, to: [2.5, 2.22, 1.05] },
    wind: keep,
    water: "water",
    orbitDatum: -0.53,
    cast: () => ({ L: [], blobs: [], move: null, all: 24 }),
    sim: {
      flat,
      fixed: [...flat, ...keep],
      group: {},
      basket: "keep_08",
      drop: 0.3,
      rest: 0.08,
      stand: 0.32,
      toys: [
        ["cplug", [1.23, 0.72, 0.03]],
        ["cplug", [2.34, 0.38, 0.03]],
        ["cplug", [3.71, 1, 0.03]],
      ],
      parcel: [3.9, 1.1, 0.055],
      goal: [1.32, 0.63, 0.055],
      stops: keep.slice(4),
      size: { carry: 1.24, look: 1.18, tidy: 1.2, clean: 1.82 },
      start: {
        carry: [4.13, 0.56, 2],
        held: [4.13, 0.56, 3],
        tidy: [3.08, 0.44, 3],
        look: [3.98, 0.47, 2],
        clean: [4.2, 0.71, 3],
      },
      jobs: {
        carry: "Carry a crate",
        look: "Check seedlings",
        tidy: "Collect litter",
        clean: "Sweep the path",
      },
      block: { part: "keep_08", by: [-1.9, -1.61], lift: 0.55 },
    },
  });
})();
