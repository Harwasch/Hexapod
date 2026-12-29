// A quiet hint that the 3D can be turned: a ghost finger (or a cursor, with a mouse) comes in, drags, and the
// place turns with it. Once anyone has turned a place themselves, it never comes back on this visit.
// Both outlines are Lucide's "pointer" and "mouse-pointer-2" (ISC licence, lucide.dev).
const FINGER =
  "M8 2a2 2 0 0 0-2 2v10l-1.76-1.76a2 2 0 0 0-2.83 2.82l3.6 3.6C6.5 21.14 8.2 22 11 22h3a8 8 0 0 0 8-8v-3a2 2 0 1 0-4 0v-1a2 2 0 1 0-4 0V9a2 2 0 1 0-4 0V4a2 2 0 0 0-2-2z";
const CURSOR =
  "M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z";

const ease = (t) => (t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t));

/** Seconds from when it starts to show until it is gone. */
export const LASTS = 4.6;

/** Where the hand is `t` seconds in: how visible, how pressed, and how far along its drag (0 to -1 and back). */
export const pose = (t) => ({
  seen: ease(t / 0.4) * (1 - ease((t - 4.1) / 0.5)),
  press: ease((t - 0.5) / 0.25) * (1 - ease((t - 3.8) / 0.25)),
  drag: -ease((t - 0.85) / 1.3) + ease((t - 2.3) / 1.4),
});

let learned = false;
const all = new Set();

/** Somebody has turned a place: no more hints. */
export function known() {
  learned = true;
  for (const stop of all) stop();
}

/** Shows the hint over a canvas, at each of `times`, in seconds of the picture being in full view. */
export function hint(canvas, orbit, times) {
  const touch = matchMedia("(pointer: coarse)").matches;
  const el = document.createElement("div");
  el.className = `ghost ${touch ? "finger" : "cursor"}`;
  el.setAttribute("aria-hidden", "true");
  el.innerHTML = `<i></i><svg viewBox="0 0 24 24"><path d="${touch ? FINGER : CURSOR}"/></svg>`;
  canvas.after(el);
  let clock = 0,
    t = -1,
    was = 0;
  const stop = () => {
    t = -1;
    el.style.opacity = 0;
  };
  all.add(stop);
  canvas.addEventListener("pointerdown", stop);
  return (dt) => {
    if (learned) return;
    if (t < 0) {
      const r = canvas.getBoundingClientRect();
      const show = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
      if (orbit.held || show < r.height * 0.8) return;
      const before = clock;
      clock += dt;
      if (!times.some((s) => before < s && clock >= s)) return;
      t = was = 0;
    }
    t += dt;
    if (t >= LASTS) return stop();
    const { seen, press, drag } = pose(t),
      w = canvas.clientWidth,
      far = Math.min(110, w * 0.24);
    orbit.turn((drag - was) * far * 0.006, 0);
    was = drag;
    el.style.opacity = seen;
    el.style.setProperty("--press", press);
    el.style.transform = `translate(${canvas.offsetLeft + w / 2 + far * (drag + 0.5)}px,${canvas.offsetTop + canvas.clientHeight * 0.7}px)`;
  };
}
