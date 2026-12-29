import "./symbols.js";
import "../src/place.js";
import "../src/twin.js";
import meshURL from "../models/dec.mesh?url";
import planTexture from "../models/dec-2048.webp?url";
import roomTexture from "../models/dec-4096.webp?url";
import { fetchMesh } from "../src/mesh.js";

const { Engine, viewProj, use, PLACES, clamp } = window.Place;
const plan = document.querySelector(".plan");
const canvas = document.querySelector("canvas");
use(PLACES.living);
const image = new Image();
image.src = plan ? planTexture : roomTexture;
const [{ meta, geometry }] = await Promise.all([fetchMesh(meshURL), image.decode()]);
const engine = new Engine(canvas.getContext("webgl", { antialias: true }), canvas);
engine.addState("dec", meta, geometry, image);
if (plan) {
  const room = engine.states.dec;
  // Mute the patterned rug so its stripes don't compete with the routes.
  const rug = room.parts.filter((p) => p.name === "rug");
  engine.states.rug = { ...room, parts: rug };
  room.parts = room.parts.filter((p) => p.name !== "rug");
  engine.coverage("floor");
}

const wide = matchMedia("(min-width:900px) and (min-aspect-ratio:6/5)");
let angle = 0.61;
function render() {
  const scale = Math.min(2, devicePixelRatio);
  const w = Math.round(canvas.clientWidth * scale);
  const h = Math.round(canvas.clientHeight * scale);
  if (!w || !h) return;
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const aspect = w / h;
  engine.begin(w, h);
  if (plan) {
    // Looking straight down. The SVG uses 100 drawing units per unit of room geometry.
    const extent = Math.max(4.6, 5 / aspect);
    const cam = viewProj(
      [2.5, 2.2999, 55],
      [2.5, 2.3, 0],
      2 * Math.atan(extent / 110),
      aspect,
      0.2,
      64,
    );
    engine.draw("rug", cam, { rag: 0, cov: "floor", pov: 1, covMix: 0.995, dim: 0.43 });
    engine.draw("dec", cam, { rag: 0, cov: "floor", pov: 1, covMix: 0.63, dim: 0.2 });
  } else {
    const target = [2.27, 2.35, 0.96];
    const distance = 13,
      pitch = 0.5;
    const eye = [
      target[0] + distance * Math.cos(pitch) * Math.sin(angle),
      target[1] - distance * Math.cos(pitch) * Math.cos(angle),
      target[2] + distance * Math.sin(pitch),
    ];
    const extent = Math.max(6.05, (wide.matches ? 8.23 : 7.55) / aspect);
    const cam = viewProj(
      eye,
      target,
      2 * Math.atan(extent / (2 * distance)),
      aspect,
      0.1,
      48,
      [0, 0.065],
    );
    engine.draw("dec", cam, { rag: 0 });
  }
  engine.flush();
}

function trace(method) {
  const group = plan.querySelector("." + method);
  const path = group.querySelector("path");
  const length = path.getTotalLength();
  function marker(tag, props) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(props)) el.setAttribute(name, value);
    group.append(el);
    return el;
  }
  const start = path.getPointAtLength(0),
    end = path.getPointAtLength(length),
    previous = path.getPointAtLength(length - 5);
  marker("circle", { cx: start.x, cy: start.y, r: 7 });
  const direction = (Math.atan2(end.y - previous.y, end.x - previous.x) * 180) / Math.PI;
  marker("polyline", {
    points: "-11,-10 1,0 -11,10",
    transform: `translate(${end.x} ${end.y}) rotate(${direction})`,
    "stroke-width": 4.4,
  });
  const cursor = marker("circle", { r: 8, class: "point", visibility: "hidden" });
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  let frame;
  function play() {
    cancelAnimationFrame(frame);
    const time = performance.now();
    cursor.setAttribute("visibility", "visible");
    function move(now) {
      const fraction = calm.matches ? 1 : clamp((now - time) / 3600, 0, 1);
      const p = path.getPointAtLength(fraction * length);
      cursor.setAttribute("cx", p.x);
      cursor.setAttribute("cy", p.y);
      if (fraction < 1) frame = requestAnimationFrame(move);
      else cursor.setAttribute("visibility", "hidden");
    }
    move(time);
  }
  const button = document.querySelector("section." + method + " button");
  button.onclick = () => {
    const selected = button.getAttribute("aria-pressed") !== "true";
    for (const node of document.querySelectorAll("section button"))
      node.setAttribute("aria-pressed", node === button && selected);
    plan.dataset.route = selected ? method : "";
    if (selected) play();
  };
  button.setAttribute("aria-pressed", false);
  if (!calm.matches) play();
}
if (plan) {
  trace("walk");
  trace("flight");
} else {
  let drag;
  const turn = (value) => {
    angle = clamp(value, 0.12, 1.28);
    render();
  };
  canvas.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, angle };
  };
  canvas.onpointermove = (e) => {
    if (e.isPrimary && drag) turn(drag.angle - ((e.clientX - drag.x) * 1.65) / canvas.clientWidth);
  };
  canvas.onlostpointercapture = () => {
    drag = null;
  };
  canvas.onkeydown = (e) => {
    if (e.key === "ArrowLeft") turn(angle - 0.1);
    else if (e.key === "ArrowRight") turn(angle + 0.1);
    else if (e.key === "Home") turn(0.61);
    else return;
    e.preventDefault();
  };
}
await document.fonts.ready;
new ResizeObserver(render).observe(canvas);
render();
document.body.dataset.ready = "true";
