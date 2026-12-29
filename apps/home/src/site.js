import { file } from "./files.js";
import { fetchMesh } from "./mesh.js";
import { qr } from "./qr.js";

// Every other place's own movement, loaded when someone picks it.
const CODE = import.meta.glob(["./places/*.js", "!./places/factory.js"]);

const NAME = "Earthling",
  APP = "Earthling Atlas"; // the company and the app: change them here and in the page title
const {
  Engine,
  Orbit,
  Cover,
  V,
  WALK,
  viewProj,
  clamp,
  smooth,
  Kit,
  Twin,
  Sim,
  spot,
  PLACES,
  use,
  Drone,
  chain,
  T,
  RZ,
  RY,
  SK,
  RX,
  four,
  human,
  at,
} = window.Place;
const TAU = Math.PI * 2;
const $ = (id) => document.getElementById(id),
  all = (q) => [...document.querySelectorAll(q)];
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches,
  small = Math.min(screen.width, screen.height) < 700;
all("[data-name]").forEach((e) => {
  e.textContent = NAME;
});
all("[data-app]").forEach((e) => {
  e.textContent = APP;
});

// every place, in the order of the line at the top
const LIST = [
    ["factory", "Factory"],
    ["warehouse", "Warehouse"],
    ["depot", "Depot"],
    ["construction", "Construction"],
    ["substation", "Substation"],
    ["lumberyard", "Lumberyard"],
    ["recovery", "Resource Recovery Center"],
    ["farm", "Farm"],
    ["store", "Store"],
    ["garden", "Garden"],
    ["living", "Living room"],
  ],
  NAMES = Object.fromEntries(LIST);
all("#reel .row")[0].innerHTML = LIST.map(
  ([k, n], i) => `<button data-p="${k}" aria-pressed="${!i}">${n}</button>`,
).join("");

// one kind of control for the whole page: plain words with a line under the chosen one, which slides to the next
const rows = all(".row").map((g) => {
  const i = document.createElement("i");
  g.append(i);
  return { g, i };
});
const slide = () =>
  rows.forEach(({ g, i }) => {
    const a = g.querySelector("[aria-pressed=true]");
    if (!a || !a.offsetWidth) return;
    const c = getComputedStyle(a),
      p = parseFloat(c.paddingLeft) || 0;
    i.style.width = a.offsetWidth - p * 2 + "px";
    i.style.transform = `translate(${a.offsetLeft + p}px,${a.offsetTop + a.offsetHeight - 6}px)`;
  });
addEventListener("resize", slide);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(slide);

const FIRST = LIST[0][0];
let W = use(PLACES[FIRST]),
  chosen = FIRST;
const anew = []; // what has to start again when another place is picked

// ---------- pages inside the page
const PAGES = ["home", "scan", "drone-scan", "help-scan", "help-fix", "help-delete"],
  TABS = [
    ["help-scan", "Scan well"],
    ["help-fix", "Fix a scan"],
    ["help-delete", "Delete a scan"],
  ];
all("[data-tabs]").forEach((t) => {
  const me = t.closest("main").id;
  t.innerHTML = TABS.map(
    ([id, n]) => `<a href="#${id}"${id === me ? ' aria-current="page"' : ""}>${n}</a>`,
  ).join("");
});
let first = true;
function route() {
  const h = location.hash.slice(1),
    page = PAGES.includes(h) ? h : "home",
    was = PAGES.find((p) => !$(p).hidden);
  PAGES.forEach((p) => {
    $(p).hidden = p !== page;
  });
  $("places").hidden = page !== "home";
  slide();
  show(page.startsWith("help") ? "living" : chosen);
  document.body.classList.toggle("full", page === "scan");
  document.body.classList.toggle("buying", page === "drone-scan");
  if (page === "drone-scan" && was !== page) goto_(0);
  if ($("pick").open) $("pick").close();
  if (page === "scan" && was !== page) rescan();
  if (page !== was || (h === page && !first)) scrollTo({ top: 0, behavior: "instant" });
  first = false;
}
addEventListener("hashchange", route);

// ---------- 3D
const views = [];
let E = null,
  glc = null,
  scale = Math.min(2, devicePixelRatio || 1);
const wait = {};
const seen = new IntersectionObserver(
  (es) =>
    es.forEach((e) => {
      const v = views.find((x) => x.el === e.target);
      if (v) {
        v.on = e.isIntersecting;
        if (v.on && v.need) v.need.forEach(load);
      }
    }),
  { rootMargin: "240px" },
);
const view = (id, need, draw, more) => {
  const el = $(id);
  if (!el) return;
  const v = Object.assign({ el, ctx: el.getContext("2d"), need, draw, on: false }, more);
  views.push(v);
  return v;
};
// the geometry goes straight to the graphics card, so the header doesn't keep it
const unpack = (m) => {
  const g = m.geometry;
  delete m.geometry;
  return g;
};
let kit = null,
  air = null,
  sens = null,
  sensing = null; // air: the drone, its case, a phone and a camera
const json = (name) =>
    fetchMesh(file(`${name}.mesh`)).then(({ meta, geometry }) => Object.assign(meta, { geometry })),
  pic = (name) =>
    new Promise((ok, no) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = no;
      i.src = file(`${name}.webp`);
    });
const sized = (w, name) =>
    `${w.dir}${name}-${(name === "dec" || name === "eve") && !w.dir && !small && E.gl.getParameter(E.gl.MAX_TEXTURE_SIZE) >= 4096 ? 4096 : 2048}`,
  state = (w, name) => Promise.all([json(w.dir + name), pic(sized(w, name))]);
const copy = (from, to) => {
  const q = E.states[from];
  E.states[to] = Object.assign({}, q, {
    parts: q.parts.map((p) => Object.assign({}, p, { off: [0, 0, 0], lift: 0, glow: 0 })),
  });
};
let flying = null,
  shared = null; // people, pets and robots: the same in every place
function load(name) {
  if (wait[name] || !E) return wait[name];
  const w = W,
    still = (f) => (x) => {
      if (w === W) f(x);
      return name;
    };
  if (name === "bots") {
    shared =
      shared ||
      json("bots").then((m) => {
        const b = unpack(m);
        kit = new Kit(E, m, b);
      });
    return (wait[name] = shared.then(() =>
      w.dir
        ? json(w.dir + "gear").then(
            still((m) => {
              const b = unpack(m);
              kit.gear = new Kit(E, m, b);
              kit.gear.of = w.name;
            }),
          )
        : null,
    ));
  }
  if (name === "drone") {
    flying =
      flying ||
      json("drone/gear").then((m) => {
        const b = unpack(m);
        air = new Kit(E, m, b);
        return name;
      });
    return (wait[name] = flying);
  }
  if (name === "sensors") {
    sensing =
      sensing ||
      json("sensors/gear").then((m) => {
        const b = unpack(m);
        sens = new Kit(E, m, b);
        return name;
      });
    return (wait[name] = sensing);
  }
  if (name === "eve")
    return (wait[name] = pic(sized(w, name)).then(
      still((i) => {
        E.eve = E.tex(i, 0, true);
      }),
    ));
  if (name === "now" && w.dir)
    return (wait[name] = load("dec").then(still(() => copy("dec", "now"))));
  return (wait[name] = state(w, name).then(
    still(([m, i]) => {
      const b = unpack(m);
      E.addState(name, m, b, i);
    }),
  ));
}
const ready = (n) =>
  !!(
    E &&
    (n === "drone"
      ? air
      : n === "sensors"
        ? sens
        : n === "bots"
          ? kit && (!W.dir || (kit.gear && kit.gear.of === W.name))
          : n === "eve"
            ? E.eve
            : E.states[n])
  );
const cov = {};
const cover = (key, state, size) => {
  if (!cov[key] && ready(state)) {
    cov[key] = new Cover(E, state, key, size || 1024);
    cov[key].reset();
  }
  return cov[key];
};

// Turn with a drag, pinch or ctrl+wheel to zoom. The page still scrolls with a finger or wheel.
function control(v, orbit, on) {
  const P = new Map();
  let gap = 0;
  const el = v.el;
  v.orbit = orbit;
  const nd = (e) => {
    const r = el.getBoundingClientRect();
    return [((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2];
  };
  el.addEventListener("pointerdown", (e) => {
    P.set(e.pointerId, [e.clientX, e.clientY]);
    try {
      el.setPointerCapture(e.pointerId);
    } catch (_) {
      /* gone */
    }
    orbit.held = true;
    if (on && on.down && P.size === 1) v.grab = on.down(nd(e), e);
  });
  el.addEventListener("pointermove", (e) => {
    const p = P.get(e.pointerId);
    if (!p) {
      if (on && on.hover) on.hover(nd(e));
      return;
    }
    const dx = e.clientX - p[0],
      dy = e.clientY - p[1];
    P.set(e.pointerId, [e.clientX, e.clientY]);
    if (P.size === 2) {
      const [a, b] = [...P.values()],
        g = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (gap) orbit.zoom(gap / g);
      gap = g;
      return;
    }
    if (v.grab) {
      on.drag(nd(e));
      return;
    }
    orbit.turn(dx * 0.006, dy * 0.005);
    if (on && on.hover) on.hover(nd(e));
  });
  const up = (e) => {
    P.delete(e.pointerId);
    gap = 0;
    if (!P.size) {
      orbit.held = false;
      if (v.grab && on.up) on.up();
      v.grab = null;
    }
  };
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);
  el.addEventListener(
    "wheel",
    (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      orbit.zoom(Math.exp(e.deltaY * 0.01));
    },
    { passive: false },
  );
  if (on && on.down)
    el.addEventListener(
      "touchstart",
      (e) => {
        const t = e.touches[0],
          r = el.getBoundingClientRect();
        if (
          on.test([
            ((t.clientX - r.left) / r.width) * 2 - 1,
            1 - ((t.clientY - r.top) / r.height) * 2,
          ])
        )
          e.preventDefault();
      },
      { passive: false },
    );
  el.tabIndex = 0;
  el.addEventListener("keydown", (e) => {
    const k = { ArrowLeft: [-30, 0], ArrowRight: [30, 0], ArrowUp: [0, 20], ArrowDown: [0, -20] }[
      e.key
    ];
    if (k) {
      e.preventDefault();
      orbit.turn(k[0] * 0.006, k[1] * 0.005);
    }
  });
}
const fit = (w, h, k) => Math.max(1, (k || 1.45) / (w / h));

// ---------- hero: scan it, see it live, let a robot try it
const LEN = [0, 17, 21],
  chap = all("#acts .ch"),
  ways = all("#how button"),
  fills = all("#acts i");
let twinH = null,
  simH = null;
const CAST = ["carry", "look", "tidy", "clean"];
let turn = 0; // a different robot each time round
const act = (v, n) => {
  v.prev = v.act;
  v.act = n;
  v.at = 0;
  if (n === 0) takeoff();
  if (n === 1) twinH = new Twin(kit);
  if (n === 2) {
    simH = new Sim(kit, "simH");
    const j = CAST[turn++ % CAST.length];
    simH.pick(j, j === "carry");
  }
  chap.forEach((b, i) => b.setAttribute("aria-pressed", i === n));
};
// scanning by drone or by hand. Until someone picks, each round shows the other way. The last scan stays behind the line of light
let fly = null,
  last = null,
  way = "drone",
  picked = false;
const takeoff = () => {
  last = fly;
  fly = new Drone.Scan(E, W, way, air, way === "hand" ? kit : null, {
    name: last && last.cov.name === "heroA" ? "heroB" : "heroA",
    size: 1024,
  });
  if (calm) {
    fly.skip(4);
    fly.finish();
  }
};
const choose = (h) => {
  way = h;
  ways.forEach((b) => b.setAttribute("aria-pressed", b.dataset.h === h));
};
const hero = view("c-hero", ["dec", "drone"], (v, w, h, dt) => {
  if (!v.need.every(ready)) return;
  if (!wait.bots) {
    load("bots");
    load("eve");
    load("sim");
  }
  if (!E.states.simH && ready("sim")) copy("sim", "simH");
  const all3 = ready("bots") && ready("eve") && ready("simH"),
    o = v.orbit;
  o.step(dt);
  v.cam = o.cam(
    w / h,
    [0, w > h ? 0.062 : 0.03],
    fit(w, h, 1.62) * clamp((w / h) * 0.75, 1.03, 1.2),
  );
  if (!v.go) {
    v.go = true;
    v.act = 0;
    v.at = 0;
    last = fly = null;
    if (way === "hand" && !kit) choose("drone");
    takeoff();
    if (!calm) fly.skip(way === "hand" ? 2 : 6.6);
    $("poster").style.opacity = 0;
  }
  v.at += dt;
  const go = v.next;
  if (go != null && (all3 || (go === 0 && v.act === 0 && ready("bots")))) {
    v.next = null;
    act(v, go);
  }
  // the picture before this one stays behind a moving line of light
  const x =
      v.prev != null && (v.act === 0 || (v.act === 2) !== (v.prev === 2)) && v.at < 1.7
        ? -0.9 + 8.4 * smooth(v.at / 1.7)
        : null,
    old = x == null ? null : { cut: x, dir: -1 },
    neu = x == null ? {} : { cut: x, dir: 1 };
  let p = 0;
  if (old && v.prev === 2) simH.draw(v.cam, { ...old, k: 1 - smooth(v.at) });
  if (v.act === 0) {
    if (!calm) fly.step(dt || 0.001);
    const k = (v.prev == null ? 1 : smooth(v.at / 0.5)) * clamp(2.4 - fly.over * 1.4, 0, 1);
    if (old && v.prev === 1) E.draw("dec", v.cam, { ...old, eve: twinH.eve, live: twinH.live(1) });
    if (old && v.prev === 0 && last)
      E.draw("dec", v.cam, { ...old, cov: last.cov.name, dim: 0.42 });
    E.draw("dec", v.cam, { cov: fly.cov.name, dim: 0.42, ...neu });
    if (old && v.prev === 0 && last) last.draw(v.cam, 1 - smooth(v.at / 0.5));
    fly.draw(v.cam, k);
    p = fly.part;
    if (fly.over > 1.7 && all3 && !calm && v.next == null) v.next = 1;
  } else if (v.act === 1) {
    if (calm) {
      twinH.t = 6;
      twinH.k = [1, 1];
    } else twinH.step(dt);
    twinH.draw(v.cam, { ...neu, mix: calm ? 1 : smooth(v.at / 0.9) });
    p = v.at / LEN[1];
  } else {
    if (!calm && v.at > 1) simH.step(dt);
    if (old)
      E.draw(
        "dec",
        v.cam,
        v.prev === 1
          ? { ...old, eve: twinH.eve, live: twinH.live(1) }
          : { ...old, cov: fly.cov.name, dim: 0.42 },
      );
    simH.draw(v.cam, { ...neu, k: x == null ? 1 : smooth((v.at - 0.9) / 0.8) });
    p = v.at / LEN[2];
  }
  if (v.act && !calm && v.at > LEN[v.act] && v.next == null) {
    v.next = (v.act + 1) % 3;
    if (!v.next && !picked) choose(way === "drone" ? "hand" : "drone");
  }
  fills.forEach((f, i) => {
    f.style.transform = `scaleX(${i === v.act ? clamp(calm ? 1 : p, 0, 1).toFixed(3) : 0})`;
  });
});
control(
  hero,
  new Orbit({
    az: 0.72,
    el: 0.5,
    d: 8.4,
    to: [2.4, 2.35, 0.95],
    idle: 0.05,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
  null,
);
anew.push(() => {
  hero.go = false;
  hero.prev = hero.next = null;
  twinH = simH = fly = last = null;
});
chap.forEach((b, i) => {
  b.onclick = () => {
    hero.next = i;
  };
});
ways.forEach((b) => {
  b.onclick = () => {
    picked = true;
    if (b.dataset.h === way && hero.act === 0) return;
    choose(b.dataset.h);
    hero.next = 0;
  };
});

// ---------- by hand or by drone: the same place, the same moment, two ways. Turning one turns both
const both = new Orbit({
    az: 0.72,
    el: 0.52,
    d: 8.6,
    to: [2.4, 2.3, 0.85],
    idle: 0.05,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
  pair = {};
["hand", "drone"].forEach((how) => {
  const v = (pair[how] = view("w-" + how, ["dec", "drone", "bots"], (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    const mate = pair[how === "hand" ? "drone" : "hand"],
      make = () =>
        new Drone.Scan(E, W, how, air, how === "hand" ? kit : null, {
          name: "w" + how,
          size: 1024,
        });
    if (!v.scan) {
      v.scan = make();
      if (calm) {
        v.scan.skip(4);
        v.scan.finish();
      }
    }
    if (how === "drone" || !mate.on) both.step(dt);
    if (!calm) v.scan.step(dt || 0.001);
    const S = v.scan,
      out = clamp(S.over - 1.6, 0, 1);
    if (S.over > 2.6 && (!mate.on || !mate.scan || mate.scan.over > 2.6)) {
      v.scan = null;
      if (mate.on) mate.scan = null;
    }
    const cam = (v.cam = both.cam(w / h, [0, 0.01], fit(w, h, 1.5)));
    E.draw("dec", cam, { cov: "w" + how, dim: 0.42 });
    S.draw(cam, how === "hand" ? 1 - out : 1);
  }));
  control(v, both);
});
anew.push(() => {
  pair.hand.scan = pair.drone.scan = null;
});

// ---------- what keeps the twin live
// how much bigger each model may be where its column is narrow, on a phone, and still fit
const ROOM = {
  cam: 1.5,
  phone: 1.5,
  any: 1.15,
  robot: 1.5,
  thermal: 1.42,
  lidar: 1.15,
  state: 1.25,
  plc: 1.24,
  vib: 1.12,
  gauge: 1.18,
  puck: 1.5,
  air: 1.5,
  motion: 1.35,
  leak: 1.05,
  weather: 1.05,
  scale: 1.22,
};
const mini = (id, need, d, el, az, draw) =>
  view(id, need, (v, w, h, dt, now) => {
    if (!v.need.every(ready)) return;
    const a = az + (calm ? 0 : 0.3 * Math.sin(now * 0.45)),
      c = Math.cos(el),
      D = (d * Math.max(1, (1.2 * h) / w)) / (h > w * 0.9 ? ROOM[id.slice(2)] || 1 : 1);
    draw(
      viewProj(
        [Math.cos(a) * c * D, Math.sin(a) * c * D, Math.sin(el) * D],
        [0, 0, 0],
        0.5,
        w / h,
        0.02,
        30,
      ),
      calm ? 2 : now,
    );
  });
mini("s-cam", ["bots"], 0.86, 0.14, -0.65, (cam, t) =>
  kit.draw(cam, [["cam", chain(RZ(0.25 * Math.sin(t * 0.7)), RY(0.2), SK(2.1))]]),
);
mini("s-phone", ["drone"], 0.46, 0.16, -0.65, (cam) => air.draw(cam, [["phone", SK(1)]]));
mini("s-any", ["drone"], 0.66, 0.16, -0.65, (cam) =>
  air.draw(cam, [["tricam", T(-0.03, 0, 0.035)]]),
);
mini("s-robot", ["bots"], 2.0, 0.2, -0.75, (cam, t) => {
  const m = { p: [0, 0, 0], h: 0, s: t * 0.5, sp: 0.8, v: 1 };
  kit.draw(
    cam,
    four(m, t, 0).L.map((q) => {
      const o = q.slice();
      o[1] = chain(T(0, 0, -0.33), q[1]);
      return o;
    }),
  );
});
mini("s-puck", ["bots"], 0.8, 0.12, -1.0, (cam) => kit.draw(cam, [["puck", SK(2.6)]]));

const show1 = (id, d, el, az, draw) => mini("s-" + id, ["sensors"], d, el, az, draw),
  wob = (t) => Math.sin(t * 0.6),
  AQUA = [0.25, 0.82, 0.79];
show1("thermal", 0.74, 0.14, -0.7, (cam, t) => sens.draw(cam, [["thermal", RZ(0.2 * wob(t))]]));
show1("lidar", 0.78, 0.3, -0.65, (cam, t) => {
  sens.draw(cam, [
    ["lidar", SK(1)],
    ["lidarhead", RZ(t * 3)],
  ]);
  const S = [],
    a = t * 3;
  for (let i = -3; i < 4; i++)
    S.push([
      [0.1 * Math.cos(a), 0.1 * Math.sin(a), 0],
      [0.34 * Math.cos(a + i * 0.09), 0.34 * Math.sin(a + i * 0.09), 0],
      0.9,
      0,
    ]);
  sens.wire(cam, S, 0.006, AQUA, 0.8, true);
});
mini("s-state", ["bots"], 3.5, 0.12, -0.7, (cam, t) => {
  const q = human({ p: [0, 0, 0], h: 0, s: t * 0.5, sp: 0.85, v: 1 }, t, 0, 0, 0).L.map((x) => {
    const o = x.slice();
    o[1] = chain(T(0, 0, -0.68), x[1]);
    return o;
  });
  kit.draw(cam, q);
  const P = [];
  q.forEach(([n, m], i) => {
    if (n === "uhead" || n === "ubody") return;
    const p = at(m, [0, 0, 0]);
    P.push(p[0], p[1], p[2], 0.55 + 0.45 * Math.sin(t * 4 - i));
  });
  E.lines(cam, P, [...AQUA, 1], E.gl.POINTS, 5.5 * scale, false);
});
show1("tag", 0.66, 0.12, -0.55, (cam, t) => {
  const p = [0.05, 0.055, -0.055];
  sens.draw(cam, [
    ["tagcard", T(-0.02, -0.02, 0.02)],
    ["tagdisc", T(...p)],
  ]);
  for (let i = 0; i < 2; i++) {
    const u = (t * 0.45 + i / 2) % 1,
      S = [];
    for (let k = 0; k < 40; k++) {
      const a = (k / 40) * TAU,
        b = ((k + 1) / 40) * TAU,
        R = 0.068 + 0.075 * u;
      S.push([
        [p[0], p[1] + R * Math.cos(a), p[2] + R * Math.sin(a)],
        [p[0], p[1] + R * Math.cos(b), p[2] + R * Math.sin(b)],
      ]);
    }
    sens.wire(cam, S, 0.007, AQUA, (1 - u) * 0.9, true);
  }
});
show1("plc", 0.86, 0.18, -0.62, (cam) => sens.draw(cam, [["plc", T(0, 0.01, 0.03)]]));
show1("power", 0.92, 0.24, -0.75, (cam) => sens.draw(cam, [["clamp", RZ(0.5)]]));
show1("vib", 0.84, 0.3, -0.7, (cam, t) =>
  sens.draw(cam, [["vib", T(0.0025 * Math.sin(t * 61), 0, 0.01 + 0.003 * Math.sin(t * 47))]]),
);
show1("gauge", 0.92, 0.14, -0.5, (cam, t) =>
  sens.draw(cam, [
    ["gauge", SK(1)],
    [
      "needle",
      chain(T(0.0275, 0, 0.05), RX(0.55 + 0.3 * Math.sin(t * 0.9) + 0.05 * Math.sin(t * 5))),
    ],
  ]),
);
show1("air", 0.82, 0.12, -0.6, (cam) => sens.draw(cam, [["air", SK(1)]]));
show1("motion", 0.72, 0.1, -0.45, (cam, t) => sens.draw(cam, [["motion", RZ(0.12 * wob(t))]]));
show1("leak", 0.76, 0.42, -0.7, (cam, t) => {
  const u = (t * 0.7) % 1;
  sens.draw(cam, [["leak", T(0, 0, 0.02)]]);
  if (u < 0.62) sens.draw(cam, [["drop", T(0.13, -0.1, 0.19 - 0.24 * (u / 0.62) ** 2)]]);
  else {
    const q = (u - 0.62) / 0.38;
    sens.ring(cam, [0.13, -0.1, -0.038], 0.02 + 0.05 * q, [0.6, 0.85, 1], 1 - q, 0.006, true);
  }
});
show1("weather", 0.92, 0.14, -0.8, (cam, t) =>
  sens.draw(cam, [
    ["weather", T(0, 0, 0.04)],
    ["cups", chain(T(0, 0.08, 0.2), RZ(t * 3.4))],
  ]),
);
show1("scale", 0.92, 0.24, -0.6, (cam, t) => sens.draw(cam, [["scale", SK(1)]]));

// every sensor feeds one living picture; the wires are drawn wherever the layout puts them
const draw1 = (P, i, dash, speed, r) => {
  const f = (x) => x.toFixed(1),
    d = "M" + P.map((z) => z.map(f).join(",")).join("L"),
    len = P.reduce(
      (m, z, j) => (j ? m + Math.hypot(z[0] - P[j - 1][0], z[1] - P[j - 1][1]) : 0),
      0,
    ),
    e = P[P.length - 1];
  return `<path d="${d}"/><path class="pulse" d="${d}" style="--l:${(len + dash).toFixed(0)}px;stroke-dasharray:${dash}px ${len.toFixed(0)}px;animation-duration:${(len / speed + 1.4).toFixed(2)}s;animation-delay:-${((i * 1.37) % 4).toFixed(2)}s"/><circle class="pin" cx="${f(e[0])}" cy="${f(e[1])}" r="${r}"/>`;
};
// on a wide screen: six above, six below, three on each side
const tracks = (list, n, foot) => {
  const cx = (n.l + n.r) / 2,
    H = n.b - n.t,
    b = H * 0.4,
    a = Math.min(H * 0.74, (n.r - n.l) * 0.46),
    cy = n.t + H * 0.54,
    g = 7,
    gap = Math.min(30, a / 8);
  return list
    .map((q, i) => {
      const x = (q.pic.l + q.pic.r) / 2,
        y = (q.pic.t + q.pic.b) / 2,
        s = x < cx ? 1 : -1;
      let P;
      if (i > 5 && i < 12) {
        // straight in, then a slant onto the edge
        const sx = s > 0 ? q.pic.r + 2 : q.pic.l - 2,
          Y = y - cy,
          e = clamp(Y, -0.4 * b, 0.4 * b),
          px = cx - s * a * Math.sqrt(1 - (e / b) ** 2),
          m = Math.abs(Y - e);
        P = [
          [sx, y],
          [px - s * m, y],
        ];
        if (m > 1) P.push([px, cy + e]);
      } else {
        // down between its neighbours, along its own lane, then into the twin
        const low = i > 11,
          v = low ? -1 : 1,
          k = Math.abs((low ? i - 12 : i) - 2.5) - 0.5,
          px = cx - s * (k + 0.5) * gap,
          py = low ? foot : cy - b,
          edge = low ? q.pic.t : q.pic.b,
          ly = edge + v * (low ? clamp((edge - foot - 8) / 3, 4, 8) * (k + 1) : 9 + 8 * k),
          out = k > 1,
          sx = s > 0 ? q.pic.r + 2 : q.pic.l - 2,
          vx = out ? x + (s * (q.box.r - q.box.l)) / 2 : x;
        P = [
          ...(out
            ? [
                [sx, y],
                [vx - s * g, y],
                [vx, y + v * g],
              ]
            : [[x, edge + v * 2]]),
          [vx, ly - v * g],
          [vx + s * g, ly],
          [px - s * g, ly],
          [px, ly + v * g],
          [px, py],
        ];
      }
      return draw1(P, i, 14, 150, 2.8);
    })
    .join("");
};
// on a phone the sensors stand all the way round the twin: five above, five below, four on each side
const tight = matchMedia("(max-width:820px)");
const around = (list, n, foot) => {
  const cx = (n.l + n.r) / 2,
    w = n.r - n.l,
    a = w * 0.47,
    b = a * 0.8,
    cy = (n.t + n.b) / 2 + w * 0.02,
    f = (x) => x.toFixed(1);
  let H = "",
    D = "";
  list.forEach((q, i) => {
    const x = (q.pic.l + q.pic.r) / 2,
      y = (q.pic.t + q.pic.b) / 2,
      side = i > 4 && i < 13;
    let P;
    if (side) {
      const s = x < cx ? 1 : -1,
        sx = s > 0 ? q.pic.r + 2 : q.pic.l - 2,
        X = Math.abs(sx - cx),
        Y = y - cy;
      if (Y > -0.05 * w) {
        // the lower two: onto the slope of the near side, the fourth above the fifth
        const at = (h) => 0.43 * w - 1.03 * h;
        if (i % 4) {
          const m = clamp(Math.min(0.1 * w, X - at(Y - 0.1 * w) - 4), 0, 0.1 * w);
          P = [
            [sx, y],
            [cx - s * (at(Y - m) + m), y],
            [cx - s * at(Y - m), y - m],
          ];
        } else {
          const y4 = (list[i - 1].pic.t + list[i - 1].pic.b) / 2,
            t = clamp((X - 4 - 0.43 * w + 1.03 * Y) / 2.03, 8, y - y4 - 0.03 * w),
            e = at(Y - t);
          P = [
            [sx, y],
            [sx + s * 4, y],
            [sx + s * (4 + t), y - t],
          ];
          if (X - 4 - t > e + 2) P.push([cx - s * e, y - t]);
        }
      } else {
        const py = cy + Math.max(Y, -0.86 * b),
          px = cx - s * a * Math.sqrt(1 - (((py - cy) / b) * 0.86) ** 2) - s * 3,
          m = Math.min(py - y, Math.abs(px - sx) - 3);
        P = [
          [sx, y],
          [px - s * m, y],
          [px, y + m],
        ];
        if (m < py - y) P.push([px, py]);
      }
    } else {
      const low = i > 12,
        v = low ? -1 : 1,
        c = (low ? i - 13 : i) - 2,
        s = Math.sign(-c),
        k = Math.abs(c),
        px = cx + c * 13,
        py = low ? foot : cy - b - 8,
        y0 = low ? q.pic.t - 2 : q.pic.b + 2;
      if (!k)
        P = [
          [x, y0],
          [x, py],
        ];
      else {
        const out = k > 1,
          sx = out ? x + s * ((q.pic.r - q.pic.l) / 2 + 2) : x,
          vx = out ? sx + s * 9 : x,
          ly = (low ? q.pic.t : q.pic.b) + v * (k > 1 ? 15 : 8),
          g = 5;
        P = [
          ...(out
            ? [
                [sx, y],
                [vx - s * g, y],
                [vx, y + v * g],
              ]
            : [[x, y0]]),
          [vx, ly - v * g],
          [vx + s * g, ly],
          [px - s * g, ly],
          [px, ly + v * g],
          [px, py],
        ];
      }
    }
    const d = "M" + P.map((z) => z.map(f).join(",")).join("L"),
      len = P.reduce(
        (m, z, j) => (j ? m + Math.hypot(z[0] - P[j - 1][0], z[1] - P[j - 1][1]) : 0),
        0,
      ),
      e = P[P.length - 1];
    H += `<path d="${d}"/>`;
    D += `<path class="pulse" d="${d}" style="--l:${(len + 10).toFixed(0)}px;stroke-dasharray:10px ${len.toFixed(0)}px;animation-duration:${(len / 90 + 1.4).toFixed(2)}s;animation-delay:-${((i * 1.37) % 4).toFixed(2)}s"/><circle class="pin" cx="${f(e[0])}" cy="${f(e[1])}" r="2.4"/>`;
  });
  return H + D;
};
let hub = null;
const node = view("s-twin", ["dec", "bots", "eve"], (v, w, h, dt) => {
  if (!v.need.every(ready)) return;
  if (!hub) {
    hub = new Twin(kit);
    hub.t = 5;
    hub.k = [1, 1];
  }
  if (!calm) hub.step(dt);
  v.orbit.step(dt);
  hub.draw((v.cam = v.orbit.cam(w / h, [0, 0.02], fit(w, h, 1.5))), { mix: 1 });
});
control(
  node,
  new Orbit({
    az: 0.72,
    el: tight.matches ? 0.74 : 0.5,
    d: 8.4,
    to: [2.4, 2.35, 0.85],
    idle: 0.06,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
);
anew.push(() => {
  hub = null;
});
const net = $("net"),
  wires = $("wires");
// like tracks on a circuit board: out of each sensor, down the gap beside it, into the twin
const weave = () => {
  const o = net.getBoundingClientRect();
  if (!o.width) return;
  const rel = (e) => {
    const q = e.getBoundingClientRect();
    return { l: q.left - o.left, r: q.right - o.left, t: q.top - o.top, b: q.bottom - o.top };
  };
  wires.innerHTML = (tight.matches ? around : tracks)(
    all("#net li:not(.node)").map((li) => ({ box: rel(li), pic: rel(li.firstElementChild) })),
    rel($("s-twin")),
    rel(all(".node b")[0]).b + (tight.matches ? 8 : 5),
  );
};
if (window.ResizeObserver) new ResizeObserver(weave).observe(net);
else addEventListener("resize", weave);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(weave);

// ---------- the live place
let twin = null;
const tags = all("#tags span"),
  eyes = all("#eyes button");
const place = (el, v, p, w, h) => {
  const q = spot(v.cam, p);
  el.style.transform = `translate(${((q[0] * w) / scale).toFixed(1)}px,${((q[1] * h) / scale).toFixed(1)}px)`;
};
const lv = view("c-live", ["dec", "bots", "eve"], (v, w, h, dt) => {
  if (!v.need.every(ready)) return;
  if (!twin) {
    twin = new Twin(kit);
    if (calm) {
      twin.t = 6;
      twin.k = [1, 1];
    }
  }
  if (!calm) twin.step(dt);
  else
    [0, 1].forEach((i) => {
      twin.k[i] = +twin.on[i];
    });
  v.orbit.step(dt);
  v.cam = v.orbit.cam(w / h, [0, 0.03], fit(w, h, w / h > 1.25 ? 1.95 : 1.4));
  twin.draw(v.cam);
  const r = twin.read(),
    up = twin.t > 3.4;
  r.forEach((n, i) => {
    const e = tags[i];
    if (e.dataset.v !== n) {
      e.dataset.v = n;
      e.firstElementChild.textContent = n;
    }
    e.classList.toggle("up", up);
    place(e, v, W.sense[i].at, w, h);
  });
});
control(
  lv,
  new Orbit({
    az: 0.72,
    el: 0.5,
    d: 8.2,
    to: [2.4, 2.4, 0.9],
    idle: 0.06,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
);
anew.push(() => {
  twin = null;
  eyes.forEach((e) => e.setAttribute("aria-pressed", true));
});
const mixc = (a, b, k) => "rgb(" + a.map((x, i) => Math.round(x + (b[i] - x) * k)).join() + ")";
["c-eye1", "c-eye2"].forEach((id, i) => {
  view(id, ["dec", "bots", "eve"], (v, w, h) => {
    if (!twin) return;
    v.under = mixc(...W.eyes[i].under, twin.eve);
    twin.feed(i, w, h);
  });
  eyes[i].onclick = () => {
    twin &&
      ((twin.on[i] = !twin.on[i]),
      (twin.t = Math.max(twin.t, 4)),
      eyes[i].setAttribute("aria-pressed", twin.on[i]));
  };
});

// ---------- the process: four steps, each with its own moving picture. min: how much must show before it plays
const phase = (u, a, b) => smooth((u - a) / (b - a)),
  again4 = (v, len, dt) => {
    v.u = (v.u || 0) + (calm ? 0 : dt);
    const start = !v.born || v.u > len;
    if (start) {
      v.fade = v.born ? 0.5 : 0;
      v.u = calm ? v.still : 0;
      v.born = true;
    } else v.fade = Math.max(0, (v.fade || 0) - dt);
    v.smear = v.fade > 0 ? 0.16 : 0;
    return start;
  };
const part = (id, need, still, min, draw, o) => {
    const v = view(id, need, draw, { still, min });
    control(v, new Orbit(o));
    return v;
  },
  wideOf = (w, h) => Math.max(1, 1.5 / (w / h));

const inHand = (cam, eye, to, k) => {
  const d = V.sub(to, eye);
  air.draw(
    cam,
    [
      [
        "phone",
        chain(
          T(...eye),
          RZ(Math.atan2(d[1], d[0])),
          RY(-Math.atan2(d[2], Math.hypot(d[0], d[1]))),
          SK(1.6),
        ),
      ],
    ],
    { k },
  );
};
// 1: up close, row by row, every point the phone measures
const ROWS = 5,
  sweep = (t) => {
    const r = Math.min(ROWS - 0.001, t * ROWS),
      k = Math.floor(r),
      f = smooth(r - k),
      q = W.close,
      wd = q.x[1] - q.x[0],
      x = k % 2 ? q.x[0] + wd * f : q.x[1] - wd * f,
      z = q.z[0] - ((k + smooth((r - k - 0.8) / 0.2)) * (q.z[0] - q.z[1])) / (ROWS - 1);
    return { eye: [x * 0.86 + 0.4, q.stand, 0.5 + z * 0.5], to: [x, q.y, z] };
  };
part(
  "p-scan",
  ["dec", "drone"],
  6,
  0.3,
  (v, w, h, dt) => {
    const c = v.need.every(ready) && cover("close", "dec", small ? 1024 : 2048);
    if (!c) return;
    const fresh = again4(v, 12.6, dt),
      scan = (u, s) => {
        const q = sweep(clamp(u / 10, 0, 1)),
          cam = viewProj(q.eye, q.to, 1, 0.62, 0.05, 30);
        for (let i = 0; i < (small ? 6 : 9); i++) {
          v.k = ((v.k || 0) + 0.618034) % 1;
          const y = Math.sin(v.k * 91.7) * 0.9,
            hit = E.hit("dec", q.eye, E.ray(cam, (v.k * 2 - 1) * 0.9, y));
          if (!hit) continue;
          v.pts.push([...hit.at, u]);
          if (i < 3) c.paint(hit.at, [0.75, 0.46], [5 * s, 3.4 * s]);
        }
        while (v.pts.length > 420) v.pts.shift();
        return q;
      };
    if (fresh) {
      c.reset();
      v.pts = [];
      if (calm) for (let u = 0; u < v.still; u += 0.05) scan(u, 0.05);
    }
    const q = v.u < 10 && !calm ? scan(v.u, dt) : sweep(clamp(v.u / 10, 0, 1));
    if (v.u > 10) c.paint(W.close.full, [30, 30], [1.6 * dt, dt]);
    v.orbit.step(dt);
    const cam = v.orbit.cam(w / h, [0, 0.02], wideOf(w, h)),
      k = 1 - phase(v.u, 10, 10.8);
    E.draw("dec", cam, { cov: "close" });
    const P = [];
    v.pts.forEach((p) => {
      const a = clamp(1 - (v.u - p[3]) / 1.4, 0, 1) * k;
      if (a > 0.02) P.push(p[0], p[1] - 0.012, p[2], a);
    });
    E.lines(cam, P, [0.3, 0.95, 0.9, 1], E.gl.POINTS, 6 * scale, true);
    if (k > 0) {
      inHand(cam, q.eye, q.to, k);
      E.phone(cam, q.eye, q.to, null, k);
    }
  },
  {
    az: -0.34,
    el: 0.17,
    d: 3.75,
    to: [3.3, 4, 0.92],
    idle: 0.03,
    lim: { el: [0.05, 1.2], d: [2.4, 9], az: [-1e9, 1e9] },
  },
);

const scanner = views[views.length - 1];
anew.push(() => {
  const o = scanner.orbit,
    q = W.close;
  Object.assign(o, { az: q.az, taz: q.az, el: q.el, tel: q.el, d: q.d, td: q.d, to: q.to.slice() });
  scanner.born = false;
});

// 2: cameras and sensors fly in, snap on and start to send
const GEAR = [0.5, 1.9, 3.5, 4.2, 4.9],
  from = [
    [-0.5, -0.9, 1.1],
    [0.9, 0.1, 1.1],
    [0.5, -1.3, 0.8],
    [1.4, -0.3, 0.9],
    [0.9, -0.9, 1.2],
  ],
  ptags = all("#ptags span");
let rig = null;
const snap = (x) => {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  const q = x - 1;
  return 1 + 2.4 * q * q * q + 1.4 * q * q;
};
part(
  "p-link",
  ["dec", "bots", "eve"],
  8,
  0.3,
  (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    if (!rig) rig = new Twin(kit);
    again4(v, 12.5, dt);
    const u = v.u,
      out = phase(u, 11.6, 12.4),
      on = GEAR.map((g) => clamp((u - g) / 0.55, 0, 1)),
      put = on.map((x, i) => V.mul(from[i], 1 - snap(x)));
    rig.t = u;
    rig.eve = 0;
    rig.k = [0, 1].map((i) => phase(u, GEAR[i] + 0.75, GEAR[i] + 2.1) * (1 - out));
    v.orbit.step(dt);
    const cam = (v.cam = v.orbit.cam(w / h, [0, 0.01], wideOf(w, h)));
    rig.draw(cam, {
      mix: phase(u, 0, 0.7) * (1 - out),
      put,
      on: on.map((x) => Math.min(1, x * 2.5) * (1 - out)),
      dog: phase(u, 1.2, 1.8) * (1 - out),
      quiet: true,
      big: 1.8,
    });
    GEAR.forEach((g, i) => {
      if (i > 1 && !W.sense[i - 2]) return;
      const x = (u - g - 0.5) / 0.7;
      if (x > 0 && x < 1) {
        const at = i < 2 ? rig.eyes()[i].eye : W.sense[i - 2].at;
        E.lines(
          cam,
          [...at, 1],
          [0.35, 0.95, 0.9, 1 - x],
          E.gl.POINTS,
          (10 + 70 * x) * scale,
          false,
        );
      }
      if (i > 1 && u > g + 0.5)
        E.lines(cam, [...W.sense[i - 2].at, 1], [1, 1, 1, 1 - out], E.gl.POINTS, 7 * scale, false);
    });
    const r = rig.read();
    r.forEach((n, i) => {
      const e = ptags[i],
        up = u > GEAR[i + 2] + 0.7 && u < 11.7;
      if (e.dataset.v !== n) {
        e.dataset.v = n;
        e.firstElementChild.textContent = n;
      }
      e.classList.toggle("up", up);
      place(e, v, W.sense[i].at, w, h);
    });
  },
  {
    az: 0.6,
    el: 0.3,
    d: 7.7,
    to: [1.95, 2.75, 1.22],
    idle: 0.05,
    lim: { el: [0.1, 1.2], d: [3, 11], az: [-1e9, 1e9] },
  },
);

const linked = views[views.length - 1];
anew.push(() => {
  rig = null;
  linked.born = false;
  [tags, ptags].forEach((L) =>
    L.forEach((e) => {
      e.classList.remove("up");
      e.dataset.v = "";
    }),
  );
});
// 3: the place as it is right now. Everything that moves is a solid thing, seen from all round
part(
  "p-four",
  ["now", "bots"],
  6,
  0.3,
  (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    if (v.t == null) {
      v.t = 0;
      v.born = true;
    }
    if (!calm) v.t += dt;
    const o = v.orbit;
    if (!calm && !o.held && o.quiet > 0.6) o.taz -= dt * 0.24;
    o.step(dt);
    const cam = o.cam(w / h, [0, 0.02], Math.max(1, 1.5 / (w / h))),
      C = W.cast(v.t, true),
      M = C.move || {};
    E.states.now.parts.forEach((p) => {
      if (M[p.name]) p.off = M[p.name];
    });
    E.draw("now", cam, { moved: true, shade: Object.keys(M) });
    kit.cast(cam, C);
  },
  {
    az: 0.85,
    el: 0.4,
    d: 7,
    to: [2.5, 2.1, 0.72],
    lim: { el: [0.12, 1.35], d: [3, 13], az: [-1e9, 1e9] },
  },
);

const alive = views[views.length - 1];
anew.push(() => {
  const o = alive.orbit,
    q = W.four;
  Object.assign(o, { az: q.az, taz: q.az, el: q.el, tel: q.el, d: q.d, td: q.d, to: q.to.slice() });
  alive.t = null;
});

// 4: the robot has a plan, a chair lands in its way, it finds another
let mover = null;
part(
  "p-sim",
  ["sim", "bots"],
  4.4,
  0.3,
  (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    const run = (d, u) => {
      const k = phase(u, 1.2, 2.7),
        bk = W.sim.block,
        to = bk.by,
        P = E.states.simP.parts.filter((p) => p.name === bk.part),
        set = (k2) =>
          P.forEach((p) => {
            p.off = [to[0] * k2, to[1] * k2, bk.lift * Math.sin(k2 * Math.PI)];
            p.lift = 0.07 * Math.sin(k2 * Math.PI);
          });
      if (!v.told && u > 2.1) {
        v.told = true;
        set(1);
        mover.moved();
      }
      set(k);
      if (u > 0.5) mover.step(d * 1.15);
    };
    if (again4(v, 11.9, dt)) {
      copy("sim", "simP");
      mover = new Sim(kit, "simP");
      mover.pick("carry", true);
      mover.smart = true;
      v.told = false;
      if (calm) for (let u = 0; u < v.still; u += 0.04) run(0.04, u);
    }
    if (!calm) run(dt, v.u);
    const o = v.orbit,
      m = mover.m.p;
    if (!o.held)
      o.to = V.mix(o.to, [1.2 + m[0] * 0.45, 0.95 + m[1] * 0.5, 0.62], 1 - Math.exp(-dt * 1.6));
    o.step(dt);
    mover.draw(o.cam(w / h, [0, 0.02], wideOf(w, h)));
  },
  {
    az: 0.62,
    el: 0.46,
    d: 5.9,
    to: [2, 1.4, 0.62],
    idle: 0.04,
    lim: { el: [0.2, 1.3], d: [3, 11], az: [-1e9, 1e9] },
  },
);

const tries = views[views.length - 1];
anew.push(() => {
  mover = null;
  tries.born = false;
  tries.orbit.to = [2, 1.4, 0.62];
});

// ---------- help: a scan that never ends
const live = { t: 0 },
  LOOP = 17;
const pov = (v, w, h, dt) => {
  const c = cover("live", "dec", 1024);
  if (!c) return;
  if (!live.go) {
    live.go = true;
    for (; live.t < 4; live.t += 0.1) c.look(WALK.eye(live.t / LOOP), WALK.to(live.t / LOOP), 0.1);
  }
  if (!calm) live.t += dt;
  const T = live.t / LOOP,
    q = clamp(T, 0, 1);
  if (T > 1.18) {
    live.t = 0;
    c.reset();
  } else if (T < 1) c.look(WALK.eye(T), WALK.to(T), dt);
  else c.paint([2.5, 2.3, 1], [30, 30], [2 * dt, 0.8 * dt]);
  E.draw("dec", viewProj(WALK.eye(q), WALK.to(q), 1.12, w / h, 0.05, 30), {
    cov: "live",
    pov: 1,
    rag: 0,
  });
};

// ---------- time
const when = $("when"),
  marks = all("#ticks button");
let goal = null,
  touched = false;
const time = view("c-time", ["dec", "jul", "mar", "drone"], (v, w, h, dt) => {
  v.orbit.step(dt);
  const c = v.orbit.cam(w / h, [0, 0.03], fit(w, h, w / h > 1.25 ? 2.05 : 1.45)),
    S = ["mar", "jul", "dec"];
  if (S.every(ready)) {
    if (!touched && !calm) {
      v.auto = (v.auto || 0) + dt;
      const x = v.auto - 0.8;
      when.value =
        x < 0 ? 0 : x < 2.6 ? smooth(x / 2.6) : x < 3.6 ? 1 : 1 + smooth((x - 3.6) / 2.6);
      if (x > 6.3) touched = true;
    }
    if (goal != null) {
      const d = goal - when.value;
      when.value =
        Math.abs(d) < 0.004 ? goal : +when.value + Math.sign(d) * Math.min(Math.abs(d), dt * 0.75);
      if (+when.value === goal) goal = null;
    }
  }
  const x = +when.value,
    i = Math.min(1, Math.floor(x)),
    f = x - i,
    cut = -0.9 + f * 8.4;
  if (!S.every(ready)) E.draw("dec", c);
  else if (f <= 0.001) E.draw(S[i], c);
  else if (f >= 0.999) E.draw(S[i + 1], c);
  else {
    E.draw(S[i], c, { cut, dir: -1 });
    E.draw(S[i + 1], c, { cut, dir: 1 });
  }
  // every new scan is flown: the drone keeps to the line between the old scan and the new one
  if (S.every(ready) && ready("drone")) {
    const on = f > 0.001 && f < 0.999 && cut > 0.7 && cut < 5.5;
    v.fly = clamp((v.fly || 0) + (on ? dt : -dt) * 4, 0, 1);
    if (v.fly > 0.01) {
      const M = Drone.map(E, W),
        X = clamp(cut - 0.35 * 1.9, 0.35, 4.6),
        h0 = Math.atan2(-0.35, -1) + Math.PI;
      let z = M.low;
      for (let q = -0.6; q <= 0.6; q += 0.2)
        z = Math.max(z, M.top(clamp(X + q, 0, 5), 1.9, 0.45) + 0.4 * M.k);
      v.z = v.z == null || v.fly < 0.06 ? z : v.z + (z - v.z) * (1 - Math.exp(-dt * 2.2));
      v.sw = (v.sw || 0) + dt;
      const p = [X, 1.9, v.z],
        look = 1.15,
        b = Drone.body(p, h0, 0, 0, look, M.k, v.sw, 1),
        eye = Drone.lens(p, h0, M.k);
      air.shade(c, b.L, 0.25 * v.fly, W.sun, W.room);
      Drone.show(air, c, b, v.fly);
      Drone.view(air, c, eye, Drone.aim(h0, look), 1.0, 1.6, 0.7 * M.k, v.fly);
    }
  }
  const n = Math.round(x);
  if (n !== v.n) {
    v.n = n;
    marks.forEach((m, j) => m.setAttribute("aria-pressed", j === n));
  }
});
control(
  time,
  new Orbit({
    az: 0.72,
    el: 0.48,
    d: 8.2,
    to: [2.4, 2.4, 0.9],
    idle: 0.05,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
);
anew.push(() => {
  touched = false;
  goal = null;
  time.auto = 0;
  time.n = -1;
  marks.forEach((m, i) => {
    m.textContent = W.days[i];
  });
});
when.addEventListener("input", () => {
  touched = true;
  goal = null;
});
marks.forEach((m) => {
  m.onclick = () => {
    touched = true;
    goal = +m.dataset.v;
    if (calm) {
      when.value = goal;
      goal = null;
    }
  };
});

// ---------- robots try the job; the furniture can be moved
const parts = (n) =>
  E.states.sim.parts.filter((p) => p.name === n || (W.sim.group[n] || []).includes(p.name));
const owner = (p) =>
  Object.keys(W.sim.group).find((g) => W.sim.group[g].includes(p.name)) || p.name;
const pick = (n) => {
  if (!ready("sim") || !sim.cam) return null;
  const h = E.hit("sim", sim.cam.eye, E.ray(sim.cam, n[0], n[1]));
  return h && !W.sim.fixed.includes(h.part.name) ? h : null;
};
const floor = (n, z) => {
  const e = sim.cam.eye,
    d = E.ray(sim.cam, n[0], n[1]),
    t = (z - e[2]) / d[2];
  return t > 0 ? V.add(e, V.mul(d, t)) : null;
};
let bots = null,
  job = "tidy",
  again = 0;
const jobs = all("#jobs button"),
  said = $("said");
const sim = view("c-sim", ["sim", "bots"], (v, w, h, dt) => {
  if (!v.need.every(ready)) return;
  v.orbit.step(dt);
  v.cam = v.orbit.cam(w / h, [0, 0.03], fit(w, h, w / h > 1.25 ? 1.95 : 1.4));
  if (!bots) {
    bots = new Sim(kit, "sim");
    if (job !== "tidy") bots.pick(job);
    if (calm) for (let i = 0; i < 100; i++) bots.step(0.033);
  }
  E.states.sim.parts.forEach((p) => {
    const g = p.goal || [0, 0, 0],
      q = 1 - Math.exp(-dt * 14);
    p.off = V.mix(p.off, g, q);
    p.lift += ((p.on ? 0.05 : 0) - p.lift) * q;
  });
  if (again > 0 && (again -= dt) <= 0) bots.moved();
  if (!calm) bots.step(dt);
  bots.draw(v.cam);
  if (said.textContent !== bots.say) {
    said.textContent = bots.say;
    said.className =
      bots.say === "Bump" || bots.say === "No way through" ? "no" : bots.say === "Done" ? "ok" : "";
  }
  place(said.parentNode, v, bots.top, w, h);
  said.parentNode.classList.add("up");
});
control(
  sim,
  new Orbit({
    az: 0.72,
    el: 0.56,
    d: 8.2,
    to: [2.4, 2.3, 0.85],
    lim: { el: [0.2, 1.35], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
  {
    test: (n) => !!pick(n),
    down: (n) => {
      const h = pick(n);
      if (!h) return null;
      const g = parts(owner(h.part)),
        a = floor(n, h.at[2]);
      const G = { g, z: h.at[2], a, s: g.map((p) => (p.goal || [0, 0, 0]).slice()) };
      g.forEach((p) => {
        p.on = true;
      });
      sim.el.style.cursor = "grabbing";
      $("hint").hidden = true;
      return a ? G : null;
    },
    drag: (n) => {
      const G = sim.grab,
        b = floor(n, G.z);
      if (!b) return;
      const m = G.g[0];
      const dx = clamp(G.s[0][0] + b[0] - G.a[0], -m.min[0] + 0.06, 4.94 - m.max[0]),
        dy = clamp(G.s[0][1] + b[1] - G.a[1], -m.min[1] + 0.06, 4.54 - m.max[1]);
      G.g.forEach((p) => {
        p.goal = [dx, dy, 0.09];
      });
      $("back").hidden = false;
      if (again <= 0) again = 0.3;
    },
    up: () => {
      sim.grab.g.forEach((p) => {
        p.goal = [p.goal ? p.goal[0] : 0, p.goal ? p.goal[1] : 0, 0];
        p.on = false;
      });
      again = 0.3;
      sim.el.style.cursor = "";
    },
    hover: (n) => {
      sim.el.style.cursor = pick(n) ? "move" : "";
    },
  },
);
anew.push(() => {
  bots = null;
  again = 0;
  $("back").hidden = true;
  jobs.forEach((b) => {
    b.textContent = W.sim.jobs[b.dataset.j];
  });
  slide();
});
$("back").onclick = () => {
  E.states.sim.parts.forEach((p) => {
    p.goal = [0, 0, 0];
  });
  $("back").hidden = true;
  again = 0.4;
};
jobs.forEach((b) => {
  b.onclick = () => {
    job = b.dataset.j;
    jobs.forEach((x) => x.setAttribute("aria-pressed", x === b));
    slide();
    if (bots) {
      bots.pick(job);
      if (calm) for (let i = 0; i < 100; i++) bots.step(0.033);
    }
  };
});

// ---------- help: scan well
const still = (id, eye, to, fov, o) =>
  view(id, ["dec"], (v, w, h, dt, now) => {
    if (!ready("dec")) return;
    const opt = o ? o(v, dt, now) : { rag: 0 };
    if (opt === null) return;
    E.draw(
      "dec",
      viewProj(
        typeof eye === "function" ? eye(now) : eye,
        typeof to === "function" ? to(now) : to,
        fov * Math.max(1, (0.95 * h) / w),
        w / h,
        0.05,
        30,
      ),
      opt,
    );
    if (v.after) v.after(viewProj(eye, to, fov * Math.max(1, (0.95 * h) / w), w / h, 0.05, 30));
  });
const dist = $("dist");
let dd = 0;
const SH = [4.42, 4.26, 1.0],
  DIR = V.norm([-0.5, -1, 0.12]);
const vd = still("h-dist", [7.6, 1.2, 2.1], [3.75, 2.95, 0.95], 0.62, () => {
  const c = cover("dist", "dec", 512);
  if (!c) return null;
  const d = +dist.value;
  if (d !== dd) {
    dd = d;
    c.reset();
    const k = clamp(2.5 - d, 0, 1);
    c.paint(SH, [40, 2.6], [9, k]);
  }
  return { cov: "dist", soft: 1, rag: 0 };
});
vd.after = (c) => {
  const e = V.add(SH, V.mul(DIR, +dist.value));
  E.phone(c, e, SH, null, 1);
};
const say = () => {
  const d = +dist.value,
    k = d <= 1.5 ? ["Good", "good"] : d < 2.5 ? ["Too far", "mid"] : ["Nothing counts", "bad"];
  $("distout").textContent = (d * 3.281).toFixed(1) + " ft · " + k[0];
  $("distout").className = k[1];
};
dist.oninput = say;
say();

const CH = [1.12, 1.75, 0.55],
  AT = [
    ["Straight on", 0, 0.9],
    ["Left", -0.95, 0.85],
    ["Right", 0.95, 0.85],
    ["Above", 0.1, 1.9],
  ].map(([n, a, z], i) => {
    const b = Math.atan2(-0.47, 0.88) + a,
      r = i === 3 ? 0.65 : 1.2;
    return { n, on: i < 2, eye: [CH[0] + Math.cos(b) * r, CH[1] + Math.sin(b) * r, z] };
  });
let ak = "";
$("ang").innerHTML = AT.map(
  (a, i) => `<button data-i="${i}" aria-pressed="${a.on}">${a.n}</button>`,
).join("");
$("ang").onclick = (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const a = AT[b.dataset.i];
  a.on = !a.on;
  b.setAttribute("aria-pressed", a.on);
};
const va = still("h-ang", [4.1, -0.75, 2.5], [1.35, 1.55, 0.72], 0.62, () => {
  const c = cover("ang", "dec", 512);
  if (!c) return null;
  const k = AT.map((a) => +a.on).join("");
  if (k !== ak) {
    ak = k;
    c.reset();
    c.paint([1.12, 1.75, 0.5], [40, 1.35], [9, AT.filter((a) => a.on).length / 4]);
  }
  return { cov: "ang", soft: 1, rag: 0 };
});
va.after = (c) => AT.forEach((a) => E.phone(c, a.eye, CH, null, a.on ? 1 : 0.16));

const pan = (k) => [
  (t) => {
    const s = Math.sin(t * k);
    return [2.6 + s * 0.5, 1.2, 1.5];
  },
  (t) => {
    const s = Math.sin(t * k);
    return [2.45 + s * 1.5, 4.2, 1.0];
  },
];
still("h-slow", ...pan(calm ? 0 : 0.35), 0.95);
still("h-fast", ...pan(calm ? 0 : 5.5), 0.95).smear = 0.16;
view("h-grey", ["dec"], pov);
$("hard").innerHTML = [
  [
    "Mirrors",
    '<rect x="26" y="14" width="48" height="72" rx="24" fill="#3a4143" stroke="#f5f4f0" stroke-width="4"/><path d="M38 60 62 32M44 70 66 46" stroke="#f5f4f0" stroke-width="4" stroke-linecap="round"/>',
  ],
  [
    "Glass",
    '<path d="M32 16h36l-6 40a12 12 0 0 1-24 0zM50 68v18M36 86h28" fill="none" stroke="#f5f4f0" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
  ],
  [
    "Shiny metal",
    '<path d="M24 44h52v14a24 24 0 0 1-24 24h-4a24 24 0 0 1-24-24zM16 44h68M50 44V32" fill="none" stroke="#f5f4f0" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/><circle cx="50" cy="27" r="5" fill="#f5f4f0"/><path d="M36 58c0 8 4 13 9 15" stroke="#f5f4f0" stroke-width="4" fill="none" stroke-linecap="round"/>',
  ],
  [
    "Thin leaves",
    '<path d="M50 88V30M50 72C34 70 26 60 24 46c14 0 24 8 26 22M50 56c16-2 24-12 26-26-14 0-24 8-26 22M50 34c-6-6-6-14 0-22 6 8 6 16 0 22" fill="none" stroke="#f5f4f0" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
  ],
  [
    "Dark rooms",
    '<path d="M68 60A28 28 0 1 1 42 20a24 24 0 0 0 26 40z" fill="none" stroke="#f5f4f0" stroke-width="4" stroke-linejoin="round"/>',
  ],
  [
    "Far away",
    '<path d="M8 80 36 34l16 26 10-14 30 34z" fill="none" stroke="#f5f4f0" stroke-width="4" stroke-linejoin="round"/><circle cx="74" cy="24" r="7" fill="#f5f4f0"/>',
  ],
]
  .map(([n, s]) => `<li><svg viewBox="0 0 100 100" aria-hidden="true">${s}</svg>${n}</li>`)
  .join("");

// ---------- help: fix
const ST = [
  [
    "Upload",
    "Upload failed",
    ["Get on Wi‑Fi", "Tap Retry", "Close the app if you like. The scan stays on your iPhone"],
    "Retry",
  ],
  [
    "Align",
    "Alignment failed",
    ["Tap Keep scanning", "Go slower, back over parts you already covered", "Turn on more lights"],
    "",
  ],
  [
    "Shape",
    "Mesh failed",
    ["Tap Keep scanning", "Get within 5 feet of every surface", "Skip mirrors and glass"],
    "",
  ],
  [
    "Color",
    "Texturing failed",
    ["Tap Keep scanning", "Use steady, even light", "Pause on small details"],
    "",
  ],
];
const step = (n) => {
  $("steps").innerHTML = ST.map(
    (s, i) =>
      `<button data-i="${i}" class="${i < n ? "ok" : i === n ? "no" : ""}" aria-pressed="${i === n}">${s[0]}<i></i></button>`,
  ).join("");
  $("bars").innerHTML = ST.map(
    (s, i) => `<span class="${i < n ? "ok" : i === n ? "no" : ""}"><i></i>${s[0]}</span>`,
  ).join("");
  $("st").textContent = ST[n][1];
  $("st").className = "st bad";
  $("btns").innerHTML = ST[n][3]
    ? '<span>Keep scanning</span><span class="hot">Retry</span>'
    : '<span class="hot">Keep scanning</span><span>Higher quality</span>';
  $("do").innerHTML = ST[n][2].map((x) => `<li>${x}</li>`).join("");
};
$("steps").onclick = (e) => {
  const b = e.target.closest("button");
  if (b) {
    step(+b.dataset.i);
    $("steps").children[b.dataset.i].focus();
  }
};
step(1);
still("f-hole", [3.3, -0.6, 2.3], [1.0, 1.7, 0.75], 0.72, () => {
  const n = !cov.hole,
    c = cover("hole", "dec", 512);
  if (!c) return null;
  if (n) {
    c.paint([2, 2, 1], [40, 0.1], [9, 0]);
    [
      [2.6, 3.2, 0.3],
      [1.4, 3.6, 1],
      [2.6, 1.9, 0.1],
      [1.3, 2.2, 0.7],
      [0, 2.4, 1.6],
      [0, 3.6, 1.4],
      [3.6, 4, 1],
      [2.9, 0.8, 0],
      [2.2, 4.4, 1.7],
    ].forEach((p) => c.paint(p, [2, 1.7], [1, 0.8]));
  }
  return { cov: "hole", rag: 0.6 };
});
$("f-blur").style.filter = "blur(5px)";
still("f-blur", [3.3, 1.2, 1.35], [2.3, 2.9, 0.5], 0.7);

// ---------- help: delete
const DEL = [
  ["From your iPhone", 1, 0, "", "", ["Open Places and pick the scan", "Tap Delete", "Confirm"]],
  [
    "From the web",
    0,
    1,
    "",
    "Back within 7 days if you change your mind",
    ["Open the place", "Tap ⋯, then Delete", "Confirm"],
  ],
  ["Everything", 1, 1, "", "", ["Open Settings, then Account", "Tap Delete account", "Confirm"], 1],
];
const del = (n) => {
  const d = DEL[n];
  $("del").innerHTML = DEL.map(
    (x, i) => `<button data-i="${i}" aria-pressed="${i === n}">${x[0]}</button>`,
  ).join("");
  [
    ["onphone", d[1], d[3]],
    ["oncloud", d[2], d[4]],
  ].forEach(([id, gone, more]) => {
    $(id).className = "copy" + (gone ? " gone" : "");
    $(id).querySelector("em").textContent = gone ? more || "Deleted" : "Stays";
  });
  $("delsteps").innerHTML = d[5].map((x) => `<li>${x}</li>`).join("");
};
$("del").onclick = (e) => {
  const b = e.target.closest("button");
  if (b) {
    del(+b.dataset.i);
    $("del").children[b.dataset.i].focus();
  }
};
del(0);

// ---------- scan your space: phone or drone. SCAN is the page that scans, and the QR code opens it on the address this page is on
// on a phone the scanning page opens at once, anywhere else a QR code takes it to the phone
$("qr").outerHTML = qr(new URL("#scan", location.href).href);
const SCAN = "#scan",
  chooser = $("pick"),
  handheld =
    /iPhone|iPad|iPod|Android/i.test(navigator.userAgent) ||
    (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
let going = 0;
const both2 = [$("by-phone"), $("by-drone")];
const face = (code) => {
  clearTimeout(going);
  going = 0;
  both2.forEach((b, i) => {
    b.classList.toggle("on", code && !i);
    b.classList.toggle("off", code && !!i);
  });
  chooser.classList.toggle("asked", code);
  $("code").hidden = $("again").hidden = !code;
};
const leave = (i, hash) => {
  if (going) return;
  both2[i].classList.add("on");
  both2[1 - i].classList.add("off");
  going = setTimeout(
    () => {
      location.hash = hash;
    },
    calm ? 0 : 380,
  );
}; // the picked half fills the screen, then the next page opens
all("[data-scan]").forEach((b) => {
  b.onclick = () => {
    face(false);
    chooser.showModal();
  };
});
chooser.addEventListener("close", () => face(false));
$("shut").onclick = () => chooser.close();
$("again").onclick = () => {
  face(false);
  both2[0].focus();
};
both2[0].onclick = () => {
  if (handheld) leave(0, SCAN);
  else if (!chooser.classList.contains("asked")) {
    face(true);
    $("again").focus();
  }
};
both2[1].onclick = () => leave(1, "#drone-scan");
new IntersectionObserver((es) =>
  es.forEach((e) => {
    all(".top")[0].classList.toggle("away", e.isIntersecting);
  }),
).observe(all(".hero .big")[0]);

// copies what was just drawn into the canvas on the page
const stamp = (v, w, h) => v.ctx.drawImage(glc, 0, glc.height - h, w, h, 0, 0, w, h);
const frameOf = (c, x, y, w, h, r) => {
  c.beginPath();
  c.moveTo(x + r, y);
  c.arcTo(x + w, y, x + w, y + h, r);
  c.arcTo(x + w, y + h, x, y + h, r);
  c.arcTo(x, y + h, x, y, r);
  c.arcTo(x, y, x + w, y, r);
  c.closePath();
};
// a slow sweep across the whole place, as somebody with a phone would film it: one round in LAP seconds
const LAP = 15,
  filming = (S, asp, fov) => {
    S.G = { pl: { all: LAP }, k: 1 };
    S.pose = () => {
      const u = clamp(S.t / LAP, 0, 1) * TAU,
        az = 0.74 - 0.26 * Math.sin(u),
        el = 0.47 + 0.05 * Math.cos(u * 2),
        to = [
          2.45 - 1.15 * Math.sin(u + 0.5),
          2.35 + 0.75 * Math.sin(u * 2 + 0.4),
          0.62 + 0.22 * Math.sin(u * 2 - 0.6),
        ],
        d = 4.9,
        c = Math.cos(el);
      S.eye = [2.4 + d * c * Math.sin(az), 2.3 - d * c * Math.cos(az), 0.9 + d * Math.sin(el)];
      S.f = V.norm(V.sub(to, S.eye));
      S.fov = fov;
      S.asp = asp;
    };
    S.pose();
    return S;
  };

// the phone: the world is grey, and through the phone it is in full colour and alive. What it has seen stays in colour
let peek = null;
view(
  "k-hand",
  ["dec", "drone", "bots"],
  (v, w, h, dt, now) => {
    if (!v.need.every(ready)) return;
    const wide = 1.0,
      q = Math.min(0.66, (1.25 * w) / h),
      ph = h * q,
      pw = ph * 0.49,
      F = 2 * Math.atan(q * Math.tan(wide / 2)),
      ask = chooser.classList.contains("asked") && w > 760 * scale;
    if (!v.S) {
      v.S = filming(
        new Drone.Scan(E, W, "hand", air, null, { name: "chand", size: 1024 }),
        0.49,
        F,
      );
      v.in = 0;
    }
    const S = v.S;
    if (S.fov !== F) filming(S, 0.49, F);
    if (!calm) S.step(dt || 0.001);
    else if (!v.held) {
      v.held = 1;
      S.skip(5);
    }
    v.in = clamp((v.in || 0) + (S.t > LAP + 0.9 ? -dt * 1.6 : dt * 1.6), 0, 1);
    if (S.t > LAP + 1.6) {
      v.S = null;
    }
    v.x =
      v.x == null
        ? 0
        : v.x + ((ask ? -0.5 : w > h * 0.95 ? 0.1 : 0) - v.x) * (1 - Math.exp(-dt * 6));
    const sway = calm ? 0 : now,
      cx = w * (0.5 + v.x / 2) + h * 0.006 * Math.sin(sway * 1.1),
      cy = h * (w > h * 0.95 ? 0.47 : 0.44) + h * 0.006 * Math.sin(sway * 1.7),
      roll = 0.022 * Math.sin(sway * 0.8);
    const cam = viewProj(S.eye, V.add(S.eye, S.f), wide, w / h, 0.3, 40, [
        (cx / w) * 2 - 1,
        1 - (cy / h) * 2,
      ]),
      c = v.ctx,
      x = -pw / 2,
      y = -ph / 2,
      r = pw * 0.13,
      b = pw * 0.052;
    E.draw("dec", cam, { cov: "chand", dim: 0.45 });
    E.flush();
    c.clearRect(0, 0, w, h);
    c.globalAlpha = smooth(v.in);
    stamp(v, w, h);
    c.globalAlpha = 1;
    E.begin(w, h);
    if (!peek || peek.W !== W) peek = new Twin(kit);
    peek.t = now;
    const C = peek.life();
    peek.set("dec", C);
    E.draw("dec", cam, { ...peek.loose(C) });
    kit.cast(cam, C, { k: 1 });
    E.flush();
    c.save();
    c.translate(cx, cy);
    c.rotate(roll);
    for (let i = 5; i > 0; i--) {
      c.fillStyle = "rgba(0,0,0,.1)";
      frameOf(
        c,
        x - b - i * b * 0.55,
        y - b - i * b * 0.4,
        pw + b * 2 + i * b * 1.1,
        ph + b * 2 + i * b * 1.3,
        r + b + i * b * 0.5,
      );
      c.fill();
    }
    const g = c.createLinearGradient(x - b, y, x + pw + b, y + ph);
    g.addColorStop(0, "#d8d8d2");
    g.addColorStop(0.22, "#6e7270");
    g.addColorStop(0.5, "#a9aca8");
    g.addColorStop(0.8, "#565a59");
    g.addColorStop(1, "#c9c9c3");
    c.fillStyle = g;
    frameOf(c, x - b, y - b, pw + b * 2, ph + b * 2, r + b);
    c.fill();
    c.fillStyle = "#050606";
    frameOf(c, x - b * 0.62, y - b * 0.62, pw + b * 1.24, ph + b * 1.24, r + b * 0.62);
    c.fill();
    c.save();
    frameOf(c, x, y, pw, ph, r);
    c.clip();
    c.fillStyle = "#0e0f0f";
    c.fillRect(x, y, pw, ph);
    c.rotate(-roll);
    c.translate(-cx, -cy);
    stamp(v, w, h);
    c.restore();
    const R = pw * 0.105,
      by = y + ph - R * 2.1;
    c.lineWidth = Math.max(1.5, pw * 0.016);
    c.strokeStyle = "#ffffff66";
    c.beginPath();
    c.arc(0, by, R, 0, TAU);
    c.stroke();
    c.strokeStyle = "#3fd0c9";
    c.lineCap = "round";
    c.beginPath();
    c.arc(0, by, R, -TAU / 4, -TAU / 4 + TAU * clamp(S.t / LAP, 0.001, 1));
    c.stroke();
    c.fillStyle = "#ff4d4d";
    frameOf(c, -R * 0.36, by - R * 0.36, R * 0.72, R * 0.72, R * 0.16);
    c.fill();
    c.fillStyle = "#050606";
    c.beginPath();
    c.arc(0, y + pw * 0.085, pw * 0.032, 0, TAU);
    c.fill();
    c.restore();
  },
  { solo: true },
);

// the drone: right behind it as it films, colour spreading ahead of it
view(
  "k-fly",
  ["dec", "drone", "bots"],
  (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    if (!v.S) {
      v.S = new Drone.Scan(E, W, "drone", air, null, { name: "cfly", size: 1024 });
      v.S.skip(1.2);
      v.in = 0;
      v.eye = null;
    }
    const S = v.S;
    if (!calm) S.step(dt || 0.001);
    else if (!v.held) {
      v.held = 1;
      S.skip(5);
    }
    v.in = clamp((v.in || 0) + (S.over > 0.5 ? -dt * 1.6 : dt * 1.6), 0, 1);
    if (S.over > 1.2) v.S = null;
    const k = S.M.k / 1.2,
      hx = Math.cos(S.h),
      hy = Math.sin(S.h),
      a = S.h - 0.4,
      ex = [S.p[0] - Math.cos(a) * 1.3 * k, S.p[1] - Math.sin(a) * 1.3 * k, S.p[2] + 0.5 * k],
      to = [S.p[0] + hx * 0.45 * k, S.p[1] + hy * 0.45 * k, S.p[2] - 0.16 * k],
      m = 1 - Math.exp(-dt * 5);
    if (!v.eye) {
      v.eye = ex;
      v.to = to;
    } else {
      v.eye = V.mix(v.eye, ex, m);
      v.to = V.mix(v.to, to, 1 - Math.exp(-dt * 7));
    }
    const cam = viewProj(v.eye, v.to, w > h * 0.95 ? 0.95 : 1.15, w / h, 0.12, 40, [0, 0.1]),
      c = v.ctx;
    E.draw("dec", cam, { cov: "cfly", dim: 0.45 });
    kit.blobs(cam, [[S.p[0], S.p[1], 0.34 * S.M.k, 0.34 * S.M.k, S.h, 0.5]]);
    const cast_ = air.shade;
    air.shade = () => {};
    S.draw(cam, 1);
    air.shade = cast_;
    E.flush();
    c.clearRect(0, 0, w, h);
    c.globalAlpha = smooth(v.in);
    stamp(v, w, h);
    c.globalAlpha = 1;
  },
  { solo: true },
);
anew.push(() => {
  views.forEach((v) => {
    if (v.S) v.S = null;
  });
  peek = null;
});

// ---------- ordering a drone scan: a design only, nothing leaves the page and nothing is charged
// one screen, and the picture follows along. Pick a space: it films it. Fill in the address: it lands, its case closes and the label fills in. All filled in: it opens again
const typed = (i) => $(i).value.trim(),
  SHIP = ["o-name", "o-street", "o-city", "o-state", "o-zip"],
  buy = $("drone-scan"),
  what = $("o-what");
let at_ = 0,
  other = false,
  calmly = 0;
const TILE = [
  ...LIST.map(([k, n], i) => [
    k,
    k === "recovery" ? "Recovery" : n,
    `<i style="background-position:${((i % 4) * 100) / 3}% ${(i >> 2) * 50}%"></i>`,
  ]),
  [
    "other",
    "Other",
    '<svg viewBox="0 0 80 60" fill="none" stroke="#f5f4f0" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M40 8 74 28 40 52 6 28z" stroke-dasharray=".1 5"/><path d="M40 22v14M31.5 29h17" stroke-width="2.6"/></svg>',
  ],
];
$("what").innerHTML = TILE.map(
  ([k, n, pic]) =>
    `<button type="button" data-w="${k}" aria-pressed="false"${k === "recovery" ? ' aria-label="Resource Recovery Center"' : ""}>${pic}${n}</button>`,
).join("");
const kinds = all("#what button"),
  space = () => (other ? typed("o-what") || "Your space" : NAMES[chosen]);
const told = () => {
  kinds.forEach((b) => b.setAttribute("aria-pressed", b.dataset.w === (other ? "other" : chosen)));
  what.hidden = !other;
  $("ask").firstElementChild.hidden = other;
};
kinds.forEach((b) => {
  b.onclick = () => {
    clearTimeout(calmly);
    buy.classList.remove("typing");
    at_ = 0;
    other = b.dataset.w === "other";
    if (!other) {
      chosen = b.dataset.w;
      show(chosen);
    }
    told();
    if (other) what.focus({ preventScroll: true });
  };
});
const goto_ = (n) => {
    at_ = n;
    told();
  },
  full = () => SHIP.every(typed);
what.addEventListener("focus", () => {
  at_ = 0;
});
$("ship").addEventListener("focusin", () => {
  clearTimeout(calmly);
  at_ = 1;
  buy.classList.add("typing");
});
$("ship").addEventListener("focusout", () => {
  clearTimeout(calmly);
  calmly = setTimeout(() => {
    buy.classList.remove("typing");
    at_ = full() ? 2 : SHIP.some(typed) ? 1 : 0;
  }, 160);
});
$("order").onsubmit = (e) => e.preventDefault(); // nothing is sent
$("order").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
  e.preventDefault();
  const L = all("#order input").filter((x) => !x.hidden),
    n = L[L.indexOf(e.target) + 1];
  if (n) n.focus();
  else e.target.blur();
});

// a space we have no picture of: its name lies on the ground, and lights up where the drone has filmed
const DOTS = [];
for (let r = 1; r < 9; r++)
  for (let i = 0; i < r * 6; i++) {
    const a = (i / (r * 6)) * TAU + r * 0.31;
    DOTS.push([2.4 + r * 0.335 * Math.cos(a), 2.35 + r * 0.335 * Math.sin(a), 0]);
  }
const ground = (c, cam, w, h, k, S, v, az, dt) => {
  const lit = (v.lit = v.lit || {}),
    f = S.f,
    g =
      f[2] < -0.05
        ? [S.eye[0] - (f[0] * S.eye[2]) / f[2], S.eye[1] - (f[1] * S.eye[2]) / f[2]]
        : [S.p[0], S.p[1]],
    see = (id, p) => {
      const near = calm ? 1 : clamp(1.7 - Math.hypot(p[0] - g[0], p[1] - g[1]) / 0.62, 0, 1);
      return (lit[id] = Math.max(lit[id] || 0, Math.min(near, (lit[id] || 0) + dt * 2.6)));
    };
  const px = (p) => {
    const q = spot(cam, p);
    return [q[0] * w, q[1] * h];
  };
  c.save();
  c.fillStyle = "#f5f4f0";
  DOTS.forEach((p, i) => {
    const l = see("d" + i, p),
      q = px(p),
      r = Math.max(1, h * 0.0032) * (1 + 0.5 * l);
    c.globalAlpha = k * (0.16 + 0.5 * l);
    c.beginPath();
    c.arc(q[0], q[1], r, 0, TAU);
    c.fill();
  });
  const F = '600 100px "Instrument Sans",system-ui,sans-serif',
    words = space().split(/\s+/);
  c.font = F;
  let best = null;
  for (let n = 1; n <= Math.min(3, words.length); n++) {
    const L = [];
    let i = 0;
    const goal = words.join(" ").length / n;
    for (let l = 0; l < n; l++) {
      let t = words[i++] || "";
      while (i < words.length && (l === n - 1 || (t.length < goal && words.length - i > n - l - 1)))
        t += " " + words[i++];
      if (t) L.push(t);
    }
    const wide = Math.max(...L.map((t) => c.measureText(t).width)) / 100,
      size = Math.min(1.25, 4.5 / wide, 2.6 / L.length);
    if (!best || size > best.size * 1.08) best = { L, size };
  }
  const u = [Math.cos(az), Math.sin(az), 0],
    up = [-Math.sin(az) * 1.65, Math.cos(az) * 1.65, 0],
    z = best.size,
    on = (x, y) => [2.4 + u[0] * x + up[0] * y, 2.35 + u[1] * x + up[1] * y, 0.004];
  let id = 0;
  best.L.forEach((t, l) => {
    const all_ = c.measureText(t).width;
    for (let i = 0; i < t.length; i++) {
      id++;
      if (t[i] === " ") continue;
      const x =
          ((c.measureText(t.slice(0, i + 1)).width - c.measureText(t[i]).width - all_ / 2) / 100) *
          z,
        y = ((best.L.length - 1) / 2 - l) * z * 1.02 - z * 0.34,
        e = (c.measureText(t[i]).width / 100) * z,
        a = px(on(x, y)),
        b = px(on(x + e, y)),
        d = px(on(x, y + z)),
        m = (e / z) * 100,
        n = see("t" + id, on(x + e / 2, y + z * 0.35));
      c.globalAlpha = k * (0.2 + 0.8 * n);
      c.setTransform(
        (b[0] - a[0]) / m,
        (b[1] - a[1]) / m,
        (a[0] - d[0]) / 100,
        (a[1] - d[1]) / 100,
        a[0],
        a[1],
      );
      c.fillText(t[i], 0, 0);
    }
  });
  c.restore();
};

const ease = (v, to, dt, s) => v + clamp(to - v, -dt / s, dt / s);
const label = (c, cam, w, h, M, k) => {
  // the address, written onto the plate on the lid
  const P = [
      [0.314, -0.22, 0.31],
      [0.314, 0.22, 0.31],
      [0.314, -0.22, 0.12],
    ].map((p) => {
      const q = spot(cam, at(M, p));
      return [q[0] * w, q[1] * h];
    }),
    [a, b, d] = P;
  c.save();
  c.globalAlpha = k;
  c.setTransform(
    (b[0] - a[0]) / 440,
    (b[1] - a[1]) / 440,
    (d[0] - a[0]) / 190,
    (d[1] - a[1]) / 190,
    a[0],
    a[1],
  );
  const L = [
    [typed("o-name"), 600, 34, 66, 250],
    [typed("o-street"), 500, 25, 106, 300],
    [
      [typed("o-city"), [typed("o-state"), typed("o-zip")].filter(Boolean).join(" ")]
        .filter(Boolean)
        .join(", "),
      500,
      25,
      141,
      210,
    ],
  ];
  c.textBaseline = "alphabetic";
  c.fillStyle = "#efeee8";
  frameOf(c, 3, 3, 434, 184, 5);
  c.fill();
  c.fillStyle = "#15191a";
  L.forEach(([t, b2, s, y, bar]) => {
    if (!t) {
      c.fillStyle = "#c9cac5";
      frameOf(c, 24, y - s * 0.62, bar, s * 0.5, s * 0.25);
      c.fill();
      c.fillStyle = "#15191a";
      return;
    }
    c.font = `${b2} ${s}px "Instrument Sans",system-ui,sans-serif`;
    let u = t;
    while (u.length > 3 && c.measureText(u).width > 300) u = u.slice(0, -2).trimEnd() + "…";
    c.fillText(u, 24, y);
  });
  c.font = '600 17px "Instrument Sans",system-ui,sans-serif';
  c.fillStyle = "#6b716e";
  c.fillText(space(), 24, 174, 270);
  c.textAlign = "right";
  c.fillStyle = "#15191a";
  c.fillText(NAME, 418, 174);
  c.textAlign = "left";
  c.translate(352, 30);
  c.scale(2.5, 2.5);
  c.lineWidth = 2.3;
  c.lineJoin = "round";
  c.strokeStyle = c.fillStyle = "#15191a";
  c.beginPath();
  c.moveTo(13, 2);
  c.lineTo(23, 7.5);
  c.lineTo(23, 18.5);
  c.lineTo(13, 24);
  c.lineTo(3, 18.5);
  c.lineTo(3, 7.5);
  c.closePath();
  c.stroke();
  c.beginPath();
  c.moveTo(13, 13);
  c.lineTo(23, 7.5);
  c.lineTo(23, 18.5);
  c.lineTo(13, 24);
  c.closePath();
  c.fill();
  c.restore();
};
control(
  view(
    "k-ship",
    ["dec", "drone"],
    (v, w, h, dt, now) => {
      if (!v.need.every(ready)) return;
      const o = v.orbit,
        st = (v.st = v.st || { own: 0, land: 0, shut: 0, rise: 0, near: 0, fade: 0 });
      if (!v.S) {
        v.S = new Drone.Scan(E, W, "drone", air, null, { name: "cship", size: 1024 });
        if (calm) {
          v.S.skip(5);
        }
        st.fade = 0;
        v.lit = null;
      }
      const S = v.S,
        M = S.M,
        k = M.k,
        hx = M.home[0],
        hy = M.home[1],
        q = calm ? 9 : 1,
        n = at_;
      o.step(dt);
      st.fade = clamp(st.fade + dt * 1.6, 0, 1);
      st.own = ease(st.own, other ? 1 : 0, dt * q, 0.5);
      if (st.own < 0.01 && !other) v.lit = null;
      const own = smooth(st.own);
      st.near = ease(st.near, n ? 1 : 0, dt * q, 1.5);
      if (n === 1) {
        st.rise = ease(st.rise, 0, dt * q, 0.9);
        st.land = ease(st.land, 1, dt * q, 1.3);
        if (st.land > 0.98 && st.rise < 0.02) st.shut = ease(st.shut, 1, dt * q, 1.1);
      } else {
        st.shut = ease(st.shut, 0, dt * q, 0.9);
        if (st.shut < 0.35) {
          if (n === 2) {
            st.land = 1;
            st.rise = ease(st.rise, 1, dt * q, 1.8);
          } else {
            st.land = ease(st.land, 0, dt * q, 1.4);
            st.rise = ease(st.rise, 0, dt * q, 1);
          }
        }
      }
      if (n === 0 && !calm) {
        if (st.land < 0.02) {
          S.step(dt || 0.001);
          if (S.t < 6) S.step(dt || 0.001);
          if (S.over > 1.4) {
            v.S = null;
          }
        }
      }
      const m = smooth(st.near),
        land = smooth(st.land),
        rise = smooth(st.rise),
        shut = smooth(st.shut),
        air_ = 0.5 * m,
        rim = [hx, hy, air_ + (0.2 + 0.14 * rise) * k],
        tall = h > w * 1.05,
        az = o.az + m * (n === 1 || st.shut > 0.3 ? 0.52 : 0.2),
        el = o.el + (0.27 - 0.56) * m,
        far = 8.4 * fit(w, h, 1.45),
        close =
          (n === 2 && st.shut < 0.3 ? 2.25 : 1.62) *
          k *
          Math.max(1, 1.05 / (w / h)) *
          (n === 1 ? clamp(1.25 / (w / h), 0.8, 1) : 1);
      v.close = v.close == null ? close : v.close + (close - v.close) * (1 - Math.exp(-dt * 2.4));
      v.az = v.az == null ? az : v.az + (az - v.az) * (1 - Math.exp(-dt * 3));
      const d = Math.exp(Math.log(far) * (1 - m) + Math.log(v.close) * m),
        to = V.mix([2.4, 2.35, 0.85 - 0.6 * own], rim, m),
        c0 = Math.cos(el),
        eye = [
          to[0] + d * c0 * Math.sin(v.az),
          to[1] - d * c0 * Math.cos(v.az),
          to[2] + d * Math.sin(el),
        ],
        cam = viewProj(eye, to, 0.62, w / h, 0.1, 40, [0, 0.02]),
        c = v.ctx,
        K = smooth(st.fade);
      // the place, fading away as the drone comes close
      c.clearRect(0, 0, w, h);
      if (m < 0.99) {
        if (own < 0.99) {
          E.draw("dec", cam, { cov: "cship", dim: 0.3 });
          E.flush();
          c.globalAlpha = (1 - m) * K * (1 - own);
          stamp(v, w, h);
          c.globalAlpha = 1;
        }
        if (own > 0.01) ground(c, cam, w, h, (1 - m) * own, S, v, v.az, dt);
        E.begin(w, h);
        if (m < 0.02) E.gl.colorMask(false, false, false, false);
        if (m < 0.5 && own < 0.5) E.draw("dec", cam, { cov: "cship", dim: 0.3 });
        E.gl.colorMask(true, true, true, true);
      }
      if (m > 0.02) {
        const f = spot(cam, [hx, hy, air_]),
          R = w * 0.5 * Math.min(1, 1.05 / (w / h)),
          gr = c.createRadialGradient(0, 0, 0, 0, 0, R);
        gr.addColorStop(0, `rgba(120,150,148,${0.26 * m})`);
        gr.addColorStop(1, "rgba(120,150,148,0)");
        c.save();
        c.translate(f[0] * w, f[1] * h);
        c.scale(1, 0.3);
        c.fillStyle = gr;
        c.fillRect(-R, -R, R * 2, R * 2);
        c.restore();
      }
      // the drone: on its way, on the base, or above the open case
      const sit = [hx, hy, air_ + M.sit + rise * (0.34 + 0.02 * Math.sin(now * 1.4)) * k],
        p = V.mix([S.p[0], S.p[1], S.p[2] + air_], sit, land),
        spin = land > 0.97 ? smooth(clamp(st.rise * 3, 0, 1)) : 1,
        turn =
          (n === 2 ? 0.35 * Math.sin(now * 0.35) * rise : 0) + S.h + (Math.PI * 0.16 - S.h) * land,
        low = 1 - land,
        B = Drone.body(
          p,
          turn,
          S.tilt * low,
          S.bank * low,
          S.down * low + 0.1 * land,
          k,
          now,
          spin,
        ),
        D = chain(T(hx, hy, 0.012 + air_), SK(k)),
        up = (1 - shut) * 0.5,
        Q = chain(T(hx, hy, 0.012 + air_ + up * k), SK(k)),
        lid = clamp(shut * 3.2 - 0.35, 0, 1);
      if (m < 0.5 && own < 0.5)
        air.shade(cam, [["dock", D], ...B.L], 0.3 * (1 - m * 2) * K, W.sun, W.room);
      air.draw(cam, [["dock", D]], { k: K });
      if (shut < 0.995) Drone.show(air, cam, B, K);
      if (low > 0.05) Drone.view(air, cam, S.eye, S.f, S.fov, S.asp, 0.62 * k, S.beam * low * K);
      if (lid > 0.01) air.draw(cam, [["lid", Q]], { k: lid });
      E.flush();
      stamp(v, w, h);
      if (m > 0.05) {
        c.globalCompositeOperation = "screen";
        c.globalAlpha = 0.55 * m;
        stamp(v, w, h);
        c.globalAlpha = 1;
        c.globalCompositeOperation = "source-over";
      }
      if (lid > 0.4) label(c, cam, w, h, Q, clamp(lid * 2 - 0.9, 0, 1));
    },
    { solo: true },
  ),
  new Orbit({
    az: 0.72,
    el: 0.56,
    d: 8.4,
    to: [2.4, 2.35, 0.85],
    idle: 0.06,
    lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
  }),
);
goto_(0);

// ---------- the scanning page, for now a drawn preview: a slow sweep over the chosen place, in colour where the phone has looked
let me = null,
  mine = "wait";
function rescan() {
  me = null;
  mine = "wait";
  $("rec").className = "";
  $("rec").hidden = false;
  $("rec").setAttribute("aria-label", "Start scanning");
  $("made").hidden = true;
  $("far").textContent = "Move slowly";
  $("ring").style.strokeDasharray = "0 100";
}
const over = new Orbit({
  az: 0.72,
  el: 0.6,
  d: 8.4,
  to: [2.4, 2.35, 0.85],
  idle: 0.08,
  lim: { el: [0.12, 1.3], d: [3.5, 13], az: [-1e9, 1e9] },
});
control(
  view("k-view", ["dec", "drone"], (v, w, h, dt) => {
    if (!v.need.every(ready)) return;
    if (!me)
      me = filming(
        new Drone.Scan(E, W, "hand", air, null, { name: "me", size: 1024 }),
        w / h,
        w < h ? 0.95 : 0.8,
      );
    if (mine === "go") {
      me.step(dt || 0.001);
      const p = Math.min(100, Math.round((me.t / LAP) * 100));
      if (v.p !== p) {
        v.p = p;
        $("far").textContent = p + "%";
        $("ring").style.strokeDasharray = p + " 100";
      }
      if (me.t > LAP + 0.5) {
        mine = "done";
        me.finish();
        $("rec").hidden = true;
        $("made").hidden = false;
        $("far").textContent = "Your digital twin is ready";
      }
    }
    if (mine === "done") {
      over.step(dt);
      E.draw("dec", over.cam(w / h, [0, 0.04], fit(w, h, 1.5)), { cov: "me" });
    } else
      E.draw("dec", viewProj(me.eye, V.add(me.eye, me.f), me.fov, w / h, 0.3, 40), {
        cov: "me",
        dim: 0.5,
      });
  }),
  over,
);
$("rec").onclick = () => {
  if (mine === "wait") {
    mine = "go";
    $("rec").className = "on";
    $("rec").setAttribute("aria-label", "Scanning");
  }
};
anew.push(rescan);

// ---------- another place: the old one stays until the new one is here, then everything starts again in it
const picks = all("#reel button"),
  reel = $("reel"),
  gos = all(".go");
let asked = FIRST;
const script = (n) => (PLACES[n] ? Promise.resolve() : CODE[`./places/${n}.js`]());
// the chosen place slides to the middle of the line
const centre = (soft) => {
  const b = picks.find((x) => x.dataset.p === asked);
  if (reel.scrollTo)
    reel.scrollTo({
      left: b.offsetLeft + b.offsetWidth / 2 - reel.clientWidth / 2,
      behavior: soft && !calm ? "smooth" : "instant",
    });
  const i = picks.indexOf(b);
  gos[0].disabled = !i;
  gos[1].disabled = i === picks.length - 1;
};
gos.forEach((g) => {
  g.onclick = () => {
    const b = picks[picks.findIndex((x) => x.dataset.p === asked) + +g.dataset.go];
    if (b) b.onclick();
  };
});
addEventListener("resize", () => centre());
if (document.fonts && document.fonts.ready)
  document.fonts.ready.then(() => {
    slide();
    centre();
  });
centre();
const mark = () => {
  centre(true);
  picks.forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.p === asked);
    b.setAttribute("aria-busy", b.dataset.p === asked && asked !== W.name);
  });
  rows.forEach((q) => {
    if (q.g.parentNode.id === "reel") q.i.className = asked !== W.name ? "busy" : "";
  });
  slide();
};
const PLACED = new RegExp("(" + LIST.map((x) => x[1].toLowerCase()).join("|") + ")");
anew.push(() => {
  eyes.forEach((e, k) => {
    e.lastElementChild.textContent = W.eyes[k].n;
  });
  all("canvas[aria-label]").forEach((e) => {
    e.setAttribute(
      "aria-label",
      e.getAttribute("aria-label").replace(PLACED, NAMES[W.name].toLowerCase()),
    );
  });
});
anew.forEach((f) => f());
function show(n) {
  if (n === asked) return;
  asked = n;
  mark();
  if (!E || n === W.name) return;
  script(n)
    .then(() => state(PLACES[n], "dec"))
    .then(([m, i]) => {
      if (asked !== n) return;
      W.eyes.forEach((c) => {
        if (c.d) E.gl.deleteTexture(c.d);
        c.d = null;
      });
      E.drop();
      Object.keys(cov).forEach((k) => {
        delete cov[k];
      });
      Object.keys(wait).forEach((k) => {
        delete wait[k];
      });
      if (kit) kit.gear = null;
      W = use(PLACES[n]);
      const b = unpack(m);
      E.addState("dec", m, b, i);
      wait.dec = Promise.resolve("dec");
      anew.forEach((f) => f());
      views.forEach((v) => {
        if (v.on && v.need) v.need.forEach(load);
      });
      mark();
    })
    .catch((e) => {
      console.warn(e);
      if (asked === n) {
        asked = W.name;
        mark();
      }
    });
}
picks.forEach((b) => {
  b.onclick = () => {
    chosen = b.dataset.p;
    show(chosen);
  };
});

// ---------- start
function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min(0.05, (now - (frame.l || now)) / 1000);
  frame.l = now;
  if (document.hidden) return;
  let busy = 0;
  const t0 = performance.now();
  views.forEach((v) => {
    if (
      !v.on ||
      !v.el.offsetParent ||
      (chooser.open && !chooser.contains(v.el)) ||
      !v.need.some(ready)
    )
      return;
    const r = v.el.getBoundingClientRect(),
      w = Math.round(r.width * scale),
      h = Math.round(r.height * scale);
    if (w < 4 || h < 4 || r.bottom < -40 || r.top > innerHeight + 40) return;
    if (
      v.min &&
      v.born &&
      Math.min(r.bottom, innerHeight) - Math.max(r.top, 0) < v.min * Math.min(r.height, innerHeight)
    )
      return;
    if (v.el.width !== w || v.el.height !== h) {
      v.el.width = w;
      v.el.height = h;
    }
    if (glc.width < w || glc.height < h) {
      glc.width = Math.max(glc.width, w);
      glc.height = Math.max(glc.height, h);
    }
    E.dpr = scale;
    E.wind = W.wind ? { parts: W.wind, amount: 0.05, t: calm ? 0 : now / 1000 } : null;
    E.open = v.open || (v.open = [0, 0]);
    E.begin(w, h);
    v.draw(v, w, h, dt, now / 1000);
    E.flush();
    if (E.cam)
      [E.cam.eye[0] < -0.1, E.cam.eye[1] > 4.7].forEach((x, i) => {
        v.open[i] = calm ? +x : clamp(v.open[i] + (x ? dt : -dt) / 0.45, 0, 1);
      });
    if (v.solo) {
      busy++;
      return;
    }
    if (v.smear) v.ctx.globalAlpha = v.smear;
    else if (v.under) {
      v.ctx.fillStyle = v.under;
      v.ctx.fillRect(0, 0, w, h);
    } else v.ctx.clearRect(0, 0, w, h);
    v.ctx.drawImage(glc, 0, glc.height - h, w, h, 0, 0, w, h);
    v.ctx.globalAlpha = 1;
    busy++;
  });
  if (busy && dt > 0.034) {
    frame.slow = (frame.slow || 0) + 1;
    if (frame.slow > 45 && scale > 1) {
      scale = Math.max(1, scale - 0.35);
      frame.slow = 0;
    }
  } else if (frame.slow) frame.slow -= 0.5;
}
function boot() {
  glc = document.createElement("canvas");
  glc.width = glc.height = 16;
  const gl = glc.getContext("webgl", {
    antialias: true,
    stencil: true,
    alpha: true,
    premultipliedAlpha: true,
    powerPreference: "high-performance",
  });
  if (!gl) throw new Error("no webgl");
  E = new Engine(gl, glc);
  glc.addEventListener("webglcontextlost", () => {
    views.length = 0;
    flat();
  });
  route();
  views.forEach((v) => seen.observe(v.el));
  load("dec")
    .then(() => requestAnimationFrame(frame))
    .catch((e) => {
      console.warn(e);
      flat();
    });
}
function flat() {
  $("poster").style.opacity = 1;
  $("acts").hidden = true;
}
try {
  boot();
} catch (e) {
  flat();
  route();
}
