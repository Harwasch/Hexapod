export const area = {
  id: "sofa",
  name: "Lounge",
  error: 0.04,
  source: "spin",
  outline: [
    [-0.85, -2.6],
    [1, -2.6],
    [1, 0.6],
    [-0.85, 0.6],
  ],
};
export const shown = {
  scan: [area],
  order: ["sofa"],
  detail: "standard",
  heightLimit: 2,
  avoid: [],
};
export const plan = {
  revision: "one",
  shown,
  candidates: [area],
  phoneNorth: null,
  heightLimit: 3,
  reviewed: false,
};
