import "../src/place.js";
import "../src/twin.js";
import "../src/drone.js";
import "../src/places/garden.js";
import "../src/places/factory.js";
import "../src/places/warehouse.js";
import { file } from "../src/files.js";
import { fetchMesh } from "../src/mesh.js";

const {
  Engine,
  Kit,
  Drone,
  PLACES,
  use,
  T,
  SK,
  RZ,
  RX,
  chain,
  at,
  person,
  fitAll,
  viewProj,
  V,
  spot,
  smooth,
} = window.Place;
const teal = [0.247, 0.816, 0.788];
const ease = (t, a, b) => smooth((t - a) / (b - a));
const mesh = (name) => fetchMesh(file(name + ".mesh"));
async function texture(path) {
  const image = new Image();
  image.src = file(path + ".webp");
  await image.decode();
  return image;
}
export async function illustrate(id, canvas) {
  const gl = canvas.getContext("webgl", { antialias: true, stencil: true });
  if (!gl) throw new Error("WebGL unavailable");
  const E = new Engine(gl, canvas);
  const world = use(PLACES[{ a: "living", b: "garden", c: "factory", d: "warehouse" }[id]]);
  async function load(state) {
    const path = world.dir + state;
    const [{ meta, geometry }, image] = await Promise.all([
      mesh(path),
      texture(path + "-" + (world.dir ? 2048 : 4096)),
    ]);
    E.addState(state, meta, geometry, image);
  }
  const [gear, bots] = await Promise.all([
    mesh("drone/gear"),
    mesh("bots"),
    load("dec"),
    id === "b" && load("mar"),
    id === "c" &&
      texture("factory/eve-2048").then((i) => {
        E.eve = E.tex(i, 0, true);
      }),
  ]);
  const air = new Kit(E, gear.meta, gear.geometry);
  const people = new Kit(E, bots.meta, bots.geometry);
  if ("bc".includes(id)) {
    E.coverage("old");
  }
  if (id === "d") {
    const s = E.states.dec;
    // The cutaway contains one row only. Use that same subset for the depth maps.
    const rack = s.parts.filter((p) => ["rack1", "load1"].includes(p.name));
    const indices = new Uint32Array(rack.reduce((sum, p) => sum + p.count, 0));
    let start = 0;
    for (const part of rack) {
      indices.set(s.idxData.subarray(part.start, part.start + part.count), start);
      part.start = start;
      start += part.count;
    }
    s.parts = rack;
    s.meta.idx = indices.length;
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, s.idx);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
  }
  let width, height;
  function camera(to, az, el, d, span, rise = 0) {
    const eye = V.add(
      to,
      V.mul([Math.sin(az) * Math.cos(el), -Math.cos(az) * Math.cos(el), Math.sin(el)], d),
    );
    return viewProj(eye, to, 2 * Math.atan(span / (2 * d)), width / height, 0.04, 60, [0, rise]);
  }
  function pilot(cam, p, h, k, t, alpha = 1) {
    const actor = person(p, h, 0.21, 0.25, t, { push: 0.32, up: 1 });
    const clothes = { a: [0.08, 0.36, 0.36], b: [1, 1, 1] };
    const parts = fitAll(actor.L, p, k).map(([part, m]) => [part, m, 0, clothes]);
    const hand = parts.filter(([name]) => name === "pfore")[1][1];
    const eye = V.add(at(hand, [0.328, 0, 0]), [0, 0, 0.067 * k]);
    if (alpha > 0) {
      if (id !== "d") people.shade(cam, parts, 0.42 * alpha, world.sun, world.room);
      people.draw(cam, parts, { k: alpha });
      air.draw(cam, [["phone", chain(T(...eye), RZ(h), SK(k * 1.7))]], { k: alpha });
    }
    return eye;
  }
  function dock(cam, p, k, open, turn = 0) {
    const base = chain(T(...p), RZ(turn), SK(k));
    // The rear edge of the separate carrying-case lid is its hinge.
    const lid = chain(base, T(0, 0.318, 0.088), RX(-open * 1.88), T(0, -0.318, -0.088));
    air.draw(cam, [
      ["dock", base],
      ["lid", lid],
    ]);
  }
  function drone(cam, p, h, k, t, spin = 1, down = 0.45) {
    const body = Drone.body(p, h, (id === "d" ? -0.18 : 0.035) * spin, 0, down, k, t * 16, spin);
    Drone.show(air, cam, body, 1);
    return Drone.lens(p, h, k);
  }
  const views = [];
  // The site's depth test uses the real surfaces that lie between each lens and its subject.
  function depth(i, from, to, fov, aspect) {
    if (!views[i]) {
      const vp = viewProj(from, to, fov, aspect, 0.06, 9);
      views[i] = { vp, d: air.depth("dec", vp) };
    }
    return views[i];
  }
  function journey(t, yaw) {
    const cam = camera(
      [2.2, 2.34, 0.95],
      0.44 + yaw,
      0.54,
      12,
      Math.max(6.45, ((7.53 + Math.abs(yaw)) * height) / width),
      0.084,
    );
    const up = ease(t, 0.26, 0.46) * (1 - ease(t, 0.72, 0.84));
    const turn = ease(t, 0.07, 0.38) * (1 - ease(t, 0.72, 0.94));
    const drift = Math.sin(Math.PI * ease(t, 0.47, 0.73));
    const pad = [4.03, 0.92, 0.012],
      k = 1.45;
    const p = V.add(pad, [-drift * 1.06, drift * 0.86, 0.182 * k + up * (2.26 + drift * 0.1)]);
    const cams = [
      depth(0, [1.69, 0.79, 1.68], [3, 3.65, 0.55], 1.08, 0.9),
      depth(1, [4, 1, 2.48], [0.7, 2.55, 1], 1.25, 1.36),
    ];
    const reset = 1 - ease(t, 0.94, 1);
    const live = {
      cams,
      k: [ease(t, 0.03, 0.32) * reset, ease(t, 0.51, 0.68) * reset],
      mix: 0.79 * (1 - ease(t, 0.65, 0.82) * reset),
    };
    E.draw("dec", cam, { rag: 0, live });
    const delivered = ease(t, 0.17, 0.21) * (1 - ease(t, 0.89, 0.91));
    if (delivered) dock(cam, pad, k * delivered, ease(t, 0.21, 0.26) * (1 - ease(t, 0.84, 0.89)));
    const eye = pilot(
      cam,
      [1.48, 0.53],
      0.55 + turn * 0.36,
      1.1,
      t,
      1 - ease(t, 0.53, 0.61) + ease(t, 0.94, 1),
    );
    if (t < 0.34)
      Drone.view(
        air,
        cam,
        eye,
        Drone.aim(0.55 + turn * 0.36, 0.14),
        1,
        0.72,
        0.77,
        1 - ease(t, 0.24, 0.34),
      );
    if (t > 0.21 && t < 0.89) {
      const lens = drone(cam, p, 2.35 + drift * 0.32, k, t, up);
      Drone.view(
        air,
        cam,
        lens,
        Drone.aim(2.35 + drift * 0.32, 0.45),
        0.93,
        1.38,
        0.82,
        ease(t, 0.55, 0.62) * (1 - ease(t, 0.68, 0.72)),
      );
    }
    const [line, arrow] = document.querySelectorAll(".stage path");
    const [x, y] = spot(cam, eye).map((v, i) => v * (i ? canvas.clientHeight : canvas.clientWidth));
    const [end, high] = spot(cam, V.add(p, V.mul(cam.s, -0.62))).map(
      (v, i) => v * (i ? canvas.clientHeight : canvas.clientWidth),
    );
    const top = high - 6;
    line.setAttribute("d", `M${x + 3} ${y - 6} Q${x + 0.3 * (end - x)} ${top - 58} ${end} ${top}`);
    arrow.setAttribute("d", `M${end - 9} ${top - 8}l10 8-11 6`);
    line.parentElement.style.opacity = ease(up, 0.76, 1) * (1 - ease(t, 0.525, 0.57));
  }
  function garden(t, yaw) {
    const cam = camera(
      [2.1, 2.32, 0.51],
      0.17 + yaw,
      width > height ? 0.48 : 0.78,
      13,
      Math.max(5.74, (6.88 * height) / width),
      width > height ? -0.18 : -0.095,
    );
    const seam = Math.round(width * (1 - t));
    gl.enable(gl.SCISSOR_TEST);
    gl.scissor(0, 0, seam, height);
    E.draw("mar", cam, { rag: 0, cov: "old", pov: 1, covMix: 0.87 });
    if (t < 0.35) pilot(cam, [1.95, 0.56], 1.46, 0.93, t, 1 - ease(t, 0.17, 0.35));
    gl.scissor(seam, 0, width - seam, height);
    E.draw("dec", cam, { rag: 0 });
    dock(cam, [4.22, 0.57, 0.02], 1.06, 1);
    const h = 1.94;
    const eye = drone(cam, [3.08 + 0.19 * Math.cos(t * 10), 0.5, 1.24 + 0.24 * t], h, 1.52, t);
    Drone.view(air, cam, eye, Drone.aim(h, 0.65), 0.75, 1.3, 0.72, 1);
    gl.disable(gl.SCISSOR_TEST);
  }
  function night(t, yaw) {
    const dark = ease(t, 0.03, 0.23) * (1 - ease(t, 0.7, 0.87));
    const lift = ease(t, 0.31, 0.45) * (1 - ease(t, 0.63, 0.74));
    const open = ease(t, 0.23, 0.31) * (1 - ease(t, 0.74, 0.82));
    const close = ease(t, 0.08, 0.24) * (1 - ease(t, 0.82, 0.89));
    const cam = camera(
      [2.5, 2.35, 1],
      0.76 + yaw,
      0.48,
      10,
      Math.max(6.25, (7.96 * height) / width) * (1 + close * 0.065),
      close * 0.4 + 0.04,
    );
    E.draw("dec", cam, { eve: dark, rag: 0, cov: "old", pov: 1, covMix: 0.54 * dark, dim: 0.37 });
    const phone = 1 - ease(t, 0.02, 0.11) + ease(t, 0.94, 1);
    if (phone) {
      const eye = pilot(cam, [2.2, 0.74], 1.86, 0.78, t, phone);
      Drone.view(air, cam, eye, Drone.aim(1.86, 0.13), 1.08, 0.72, 0.65, phone);
    }
    gl.clear(gl.DEPTH_BUFFER_BIT);
    const fore = camera(
      [2.96, 1, 0.39],
      0.66 + yaw,
      0.49,
      3,
      Math.max(1.9, ((1.72 + Math.abs(yaw) * 0.25) * height) / width),
      -0.29,
    );
    const k = close;
    if (k > 0) {
      dock(fore, [3, 1, 0], k, open, -0.06);
      const p = [
        3 - 0.35 * lift * lift,
        1 + 0.3 * ease(t, 0.48, 0.63) * lift,
        (0.182 + lift * (0.82 + 0.04 * Math.sin(38 * t))) * k,
      ];
      const h = -1.1 - 2.86 * ease(t, 0.48, 0.57) + 2.86 * ease(t, 0.62, 0.72);
      const eye = drone(fore, p, h, k, t, lift, 0.24);
      Drone.view(
        air,
        fore,
        eye,
        Drone.aim(h, 0.24),
        0.88,
        1.22,
        0.36,
        ease(t, 0.54, 0.58) * (1 - ease(t, 0.63, 0.66)),
      );
    }
  }
  function reach(t, yaw) {
    const cam = camera(
      [3.52, 3.31, 1.58],
      1.09 + yaw,
      0.39,
      10,
      Math.max(5.16, ((4.06 + Math.abs(yaw) * 2) * height) / width),
      0.042,
    );
    const pad = [4.38, 2.77, 0.012],
      k = 0.92;
    const up = ease(t, 0.21, 0.48) * (1 - ease(t, 0.74, 0.85));
    const over = ease(t, 0.6, 0.74);
    const fly = ease(t, 0.21, 0.48) * (1 - ease(t, 0.7, 0.82));
    const p = V.add(pad, [fly * (-0.59 - 1.27 * over), -fly * 0.51, 0.182 * k + up * 2.96]);
    const h = 1.74;
    const ground = [4.26, 2.0],
      facing = 1.96;
    const phone = pilot(cam, ground, facing, 0.57, t, 0);
    const cams = [
      depth(0, phone, [3.48, 4.3, 0.6], 0.8, 1.66),
      depth(1, Drone.lens([3.79, 2.26, 3.14], h, k), [3.46, 4.22, 2.05], 0.81, 1.55),
    ];
    const live = { mix: 1, k: [1, ease(t, 0.505, 0.66) * (1 - ease(t, 0.94, 1))], cams };
    E.draw("dec", cam, { rag: 0, live });
    if (t > 0.13 && t < 0.91)
      dock(
        cam,
        pad,
        k * ease(t, 0.13, 0.16) * (1 - ease(t, 0.89, 0.91)),
        ease(t, 0.16, 0.21) * (1 - ease(t, 0.85, 0.89)),
      );
    const operator = 1 - ease(t, 0.78, 0.88) + ease(t, 0.94, 1);
    pilot(cam, ground, facing, 0.57, t, operator);
    people.cone(cam, phone, [3.48, 4.3, 0.6], 0.8, 1.66, 0.5, 0.5 * operator);
    if (t > 0.16 && t < 0.89) {
      const eye = drone(cam, p, h, k, t, up, 0.55);
      if (up > 0.7) air.cone(cam, eye, [p[0] - 0.33, 4.22, 2.05], 0.81, 1.55, 0.89, up, teal);
    }
  }
  return (time, yaw) => {
    const scale = Math.min(2, devicePixelRatio);
    width = Math.round(canvas.clientWidth * scale);
    height = Math.round(canvas.clientHeight * scale);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    E.begin(width, height);
    ({ a: journey, b: garden, c: night, d: reach })[id](time, yaw);
    E.flush();
  };
}
