import { illustrate } from "./scene.js";

const id = document.body.className;
const canvas = document.querySelector("canvas");
const stage = canvas.parentElement;
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const symbols = {
  phone:
    '<rect x="8" y="3" width="16" height="26" rx="4"/><path d="M14 25h4"/><circle cx="12" cy="7" r="1"/>',
  drone:
    '<rect x="13" y="11" width="6" height="10" rx="2"/><path d="M7 7l6 6m6 0 6-6M7 25l6-6m6 0 6 6"/><circle cx="7" cy="7" r="5"/><circle cx="7" cy="25" r="5"/><circle cx="25" cy="7" r="5"/><circle cx="25" cy="25" r="5"/>',
  box: '<path d="M16 2 29 9v14l-13 7-13-7V9zM3 9l13 7 13-7M16 16v14"/>',
  moon: '<path d="M16 3A13 13 0 1 0 29 17 12 12 0 0 1 16 3Z"/><path d="M24 4v6m-3-3h6"/>',
  sun: '<path d="M2 23h28M6 28h20M8 23a8 8 0 0 1 16 0M16 3v6m-12 2 4 4m20-4-4 4"/>',
  pause: '<path fill="currentColor" d="M10 7h3v18h-3zM19 7h3v18h-3z"/>',
  play: '<path fill="currentColor" d="M10 6v20l15-10z"/>',
  slide: '<path stroke-width="2" d="m12 11-5 5 5 5m8-10 5 5-5 5"/>',
};
const icon = (name) => `<svg viewBox="0 0 32 32" aria-hidden="true">${symbols[name]}</svg>`;
// Each control seeks to a complete still, even when reduced motion is requested.
const stories = {
  a: {
    start: 0.5,
    steps: [
      ["phone", "Just your phone", 0.16],
      ["drone", "Scheduled flights", 0.62],
      ["box", "One 3D model", 0.91],
    ],
  },
  b: {
    start: 0.53,
    steps: [
      ["phone", "First scan", 0.07, "Just your phone"],
      ["drone", "Latest scan", 0.93, "Drone on a schedule"],
    ],
  },
  c: {
    start: 0.46,
    steps: [
      ["moon", "Scheduled flights", 0.46],
      ["sun", "Morning in 3D", 0.89],
      ["phone", "Scan now with your phone", 0],
    ],
  },
  d: {
    start: 0.56,
    steps: [
      ["phone", "Just your phone", 0.12],
      ["drone", "Scheduled flights", 0.68],
      ["box", "Same 3D model", 0.91],
    ],
  },
};
const { start, steps } = stories[id];
const controls = document.querySelector(".controls");
controls.innerHTML =
  '<button class="play"></button>' +
  steps
    .map(
      ([symbol, text, , detail]) =>
        `<button class="step">${icon(symbol)}<span>${text}${detail ? `<small>${detail}</small>` : ""}</span></button>`,
    )
    .join(id === "a" ? "<i></i>" : "");
const play = controls.firstElementChild;
const buttons = [...controls.querySelectorAll(".step")];
if (id === "a")
  stage.insertAdjacentHTML(
    "beforeend",
    '<svg aria-hidden="true"><path stroke-dasharray="3 7"/><path/></svg>',
  );
if (id === "b")
  stage.insertAdjacentHTML(
    "beforeend",
    '<div class="divider"><div class="handle" aria-hidden="true">' + icon("slide") + "</div></div>",
  );
const divider = stage.querySelector(".divider");
const slider = id === "b";
if (slider) {
  canvas.setAttribute("role", "slider");
  canvas.setAttribute("aria-valuemin", 7);
  canvas.setAttribute("aria-valuemax", 93);
}

const draw = await illustrate(id, canvas);
let progress = start,
  yaw = 0,
  playing = false,
  last = 0,
  hold = 0,
  frame,
  drag,
  phase;
function render() {
  const active = steps.reduce(
    (best, step, i) =>
      Math.abs(progress - step[2]) < Math.abs(progress - steps[best][2]) ? i : best,
    0,
  );
  buttons.forEach((b, i) => b.setAttribute("aria-pressed", active === i));
  if (slider) {
    divider.style.left = `clamp(23px, ${100 * (1 - progress)}%, 100% - 25px)`;
    canvas.setAttribute("aria-valuenow", Math.round(100 * (1 - progress)));
  }
  draw(progress, yaw);
}
function tick(time) {
  if (time >= hold) {
    const dt = Math.max(0, Math.min(0.1, (time - last) / 1000));
    if (slider) {
      phase += dt * 0.47;
      progress = 0.5 + 0.43 * Math.sin(phase);
    } else progress = (progress + dt / 16) % 1;
    render();
  }
  last = time;
  frame = requestAnimationFrame(tick);
}

function run(on) {
  cancelAnimationFrame(frame);
  playing = on;
  play.innerHTML = icon(on ? "pause" : "play");
  play.setAttribute("aria-label", on ? "Pause" : "Play");
  if (on) {
    last = performance.now();
    if (slider && phase == null)
      phase = Math.asin(window.Place.clamp((progress - 0.5) / 0.43, -1, 1));
    frame = requestAnimationFrame(tick);
  }
}
function set(p, angle = yaw) {
  if (playing) run(false);
  phase = undefined;
  hold = 0;
  yaw = window.Place.clamp(angle, -0.36, 0.36);
  progress = slider ? window.Place.clamp(p, 0.07, 0.93) : window.Place.clamp(p, 0, 1);
  render();
}
play.onclick = () => {
  hold = 0;
  run(!playing);
};
buttons.forEach((button, i) => (button.onclick = () => set(steps[i][2], 0)));
canvas.onkeydown = (e) => {
  const dx = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (dx) {
    if (slider) set(progress - dx * 0.06);
    else set(progress, yaw + dx * 0.06);
  } else if (e.key === "Home") set(slider ? 1 : start, 0);
  else if (e.key === "End") set(slider ? 0 : Math.max(...steps.map((step) => step[2])), 0);
  else return;
  e.preventDefault();
};
stage.onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0) return;
  stage.setPointerCapture(e.pointerId);
  drag = { x: e.clientX, y: e.clientY, yaw };
};
stage.onpointermove = (e) => {
  if (!drag || !e.isPrimary) return;
  const dx = e.clientX - drag.x;
  if (!drag.moving && Math.abs(dx) < Math.max(4, Math.abs(e.clientY - drag.y))) return;
  drag.moving = true;
  const box = stage.getBoundingClientRect();
  if (slider) set(1 - (e.clientX - box.left) / box.width);
  else set(progress, drag.yaw - (dx * 1.7) / box.width);
};
stage.onlostpointercapture = () => {
  drag = null;
};
motion.onchange = () => {
  set(start, 0);
  run(!motion.matches);
};
new ResizeObserver(render).observe(stage);
render();
hold = performance.now() + 3200;
run(!motion.matches);
document.body.dataset.ready = "true";
