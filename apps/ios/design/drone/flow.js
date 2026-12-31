/* global renderRoom, aircraft, rehearsal, missionGuide */
const $ = (s) => document.querySelector(s),
  main = $("main"),
  world = $("#world"),
  overlay = $("#overlay");
const screens = {
  spin: [0, "Spin", "Start scan", "scanning"],
  scanning: [0, "Keep turning", null, "space", 4200],
  space: [1, "Space", "Continue", "searching"],
  searching: [2, "Searching", null, "confirm", 1700],
  confirm: [2, "Hold button", "Hold", "joining"],
  joining: [2, "Joining", null, "place", 1700],
  missing: [2, "Not found", "Try again", "searching"],
  place: [2, "Tap to place", "Place", "ready"],
  ready: [3, "Ready", "Slide to take off", "launch"],
  launch: [3, "Starting", null, "turn", 1200],
  turn: [3, "Turning", null, "lock", 1900],
  lock: [3, "Locking on", null, "explore", 1700],
  explore: [3, "Exploring", null, "low", 6000],
  lost: [3, "Lock lost", null, "land", 2100],
  low: [3, "Low battery", null, "land", 1800],
  home: [3, "Returning", null, "land", 1800],
  blocked: [3, "Ground blocked", "Land here", "land"],
  reconnect: [3, "Reconnecting", null, "stop", 3000],
  unknown: [3, "Landing unconfirmed", "Reconnect", "reconnect"],
  land: [3, "Landing", null, "swap", 2100],
  stop: [3, "Stopping", null, "land", 1400],
  swap: [4, "Landed", "Copy files", "copy"],
  battery: [4, "Swap battery", "Continue", "searching"],
  copy: [4, "Copying files", null, "wifi", 3200],
  wifi: [4, "Waiting for Wi-Fi", null, "done", 2200],
  retry: [4, "Check files", "Copy files", "copy"],
  done: [4, "Saved", "Done", "spin"],
};
const params = new URLSearchParams(location.search);
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches || params.has("reduce");
const fixed = params.has("still");
if (reduced || fixed) main.dataset.reduced = "";
if (params.has("large")) {
  main.dataset.large = "";
  document.documentElement.style.setProperty("--type", 1.45);
}
if (reduced) document.getAnimations().forEach((a) => a.cancel());
const icon = (path) =>
  `<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`;
const edges = [0, 0, 0, 0];
let state,
  start,
  last = 0,
  doorways = false,
  angle = 0,
  pitch = 0,
  zoom = 1,
  released = 0,
  pose,
  previous,
  battery = 84,
  covered = 0,
  entered = 0,
  boxOffset = 0,
  coverage = 0,
  resume = false,
  flight = false,
  drag,
  home = [0.48, 1.55];
function buzz(ms = 10) {
  navigator.vibrate?.(ms);
}
function next() {
  if (guide.advance()) return;
  if (state === "joining" && params.has("miss")) {
    params.delete("miss");
    show("missing");
    return;
  }

  if (state === "explore" && params.has("reconnect")) {
    params.delete("reconnect");
    show("reconnect");
    return;
  }
  if (["home", "low", "stop"].includes(state) && params.has("blocked")) {
    params.delete("blocked");
    show("blocked");
    return;
  }
  if (state === "explore" && resume) {
    show("home");
    return;
  }
  if (state === "battery") resume = true;
  show(screens[state][3]);
}
function show(id) {
  if (!Object.hasOwn(screens, id)) return;
  previous = fixed ? null : pose;
  if (id === "launch") {
    covered = coverage;
    battery = 84;
  }
  if (id === "low") battery = 16;
  if (!fixed && state === "explore" && id === "low") coverage = 0.63;
  if (fixed) {
    coverage = ["spin", "ready", "launch", "turn", "lock"].includes(id)
      ? 0
      : ["low", "land", "swap", "battery", "copy", "wifi", "retry"].includes(id)
        ? 0.63
        : 0.35;
    battery = ["land", "low", "blocked"].includes(id) ? 16 : 84;
  }
  state = id;
  main.dataset.state = id;
  world.style.clipPath = "";
  fingers.clear();
  boxOffset = 0;
  if (!flight) {
    zoom = 1;
    angle = pitch = released = 0;
  }
  if (id === "done") entered = performance.now();
  start = performance.now();
  last = 0;
  drag = null;
  const [step, title, action] = screens[id];
  if (id === "spin") {
    home = [0.48, 1.55];
    coverage = 0;
    resume = false;
    angle = 0;
    covered = 0;
    pose = null;
    edges.fill(0);
    doorways = false;
  }
  flight = step === 3 && id !== "ready";
  const pair = step === 2 && id !== "place";
  const back = $("#back");
  back.style.visibility = flight || step === 4 ? "hidden" : "visible";
  back.innerHTML = icon(step === 0 ? "M6 6l12 12M6 18L18 6" : "M15 5l-7 7 7 7");
  back.setAttribute("aria-label", step === 0 ? "Close" : "Back");
  back.onclick = () => show(["spin", "spin", "space", "place"][step]);
  $(".stage").innerHTML =
    ["01", "02", "03", "04", "05"][step] +
    "  " +
    Array.from(
      { length: 5 },
      (_, i) => `<i class="${i === step ? "present" : i < step ? "past" : ""}"></i>`,
    ).join("");
  $("h1").textContent = title;
  $("h1").setAttribute("aria-label", title + ", step " + (step + 1) + " of 5");
  if (!fixed && !reduced)
    $("h1").animate(
      [
        { opacity: 0.35, transform: "translateY(6px)" },
        { opacity: 1, transform: "none" },
      ],
      { duration: 240 },
    );
  $("#craft").style.display = pair || id === "place" ? "grid" : "none";
  $("#craft").className = id;
  $("#craft svg").style.width = id === "place" ? "21%" : "";
  $(".hold").style.animation = reduced ? "none" : "";
  $("aside").style.display =
    flight && !["unknown", "reconnect", "launch"].includes(id) ? "block" : "none";
  $("#edges").replaceChildren();
  const foot = $("footer");
  foot.replaceChildren();
  function button(text, click = next, cls = "primary") {
    const b = document.createElement("button");
    b.textContent = text;
    b.className = cls;
    b.onclick = () => {
      buzz();
      click();
    };
    foot.append(b);
    return b;
  }
  if (id === "blocked") {
    const box = document.createElement("button");
    box.className = "obstacle";
    box.setAttribute("aria-label", "Move box");
    box.onpointerdown = (e) => {
      box.setPointerCapture(e.pointerId);
      drag = e.clientX;
    };
    box.onpointermove = (e) => {
      if (!box.hasPointerCapture(e.pointerId)) return;
      boxOffset = e.clientX - drag;
      draw(performance.now());
    };
    box.onlostpointercapture = () => {
      if (Math.abs(boxOffset) > 54) next();
      else {
        boxOffset = 0;
        draw(performance.now());
      }
    };
    box.onclick = (e) => {
      if (!e.detail) next();
    };
    $("#edges").append(box);
  }
  if (id === "space") {
    for (let i = 0; i < 4; i++) {
      const handle = document.createElement("button");
      handle.setAttribute(
        "aria-label",
        ["Top", "Right", "Bottom", "Left"][i] + " edge, adjust with arrow keys",
      );
      if (i % 2) handle.className = "vertical";
      handle.onpointerdown = (e) => {
        handle.setPointerCapture(e.pointerId);
        drag = [i, edges[i], i % 2 ? e.clientX : e.clientY];
      };
      handle.onpointermove = (e) => {
        if (drag?.[0] === i) adjust(i, drag[1] + (i % 2 ? e.clientX : e.clientY) - drag[2]);
      };
      handle.onlostpointercapture = () => {
        drag = null;
        buzz();
      };
      handle.onkeydown = (e) => {
        if (e.key.startsWith("Arrow"))
          adjust(i, edges[i] + (["ArrowUp", "ArrowLeft"].includes(e.key) ? -1 : 1) * 5);
      };
      $("#edges").append(handle);
    }
    const toggle = button(
      "Through doorways",
      () => {
        doorways = !doorways;
        toggle.setAttribute("aria-checked", doorways);
        draw(performance.now());
      },
      "panel",
    );
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", doorways);
    toggle.innerHTML += '<i class="switch"></i>';
  }
  if (
    (flight && !["unknown", "reconnect", "launch"].includes(id)) ||
    ["scanning", "copy", "wifi", "swap"].includes(id)
  ) {
    foot.innerHTML = '<div class="stats"></div><progress aria-label="Progress" max="1"></progress>';
  }
  if (id === "swap" && !resume) button("Swap battery", () => show("battery"), "panel");
  if (id === "ready") {
    const b = button(action, next, "slide");
    b.innerHTML += "<b>" + icon("M5 12h14M12 5l7 7-7 7") + "</b>";
    b.setAttribute("aria-label", "Take off, slide right or activate");
    b.onclick = (e) => {
      if (e.detail === 0) next();
    };
    b.onpointerdown = (e) => {
      if (e.clientX - b.getBoundingClientRect().left > 68) return;
      b.setPointerCapture(e.pointerId);
      drag = [e.clientX, 0];
    };
    b.onpointermove = (e) => {
      if (!drag) return;
      const max = b.offsetWidth - 68;
      drag[1] = Math.max(0, Math.min(e.clientX - drag[0], max));
      $(".slide b").style.transform = "translateX(" + drag[1] + "px)";
      b.style.color = drag[1] > 10 ? "transparent" : "";
    };
    b.onpointerup = () => {
      if (drag && drag[1] >= (b.offsetWidth - 68) * 0.94) {
        buzz(30);
        next();
      }
    };
    b.onlostpointercapture = () => {
      drag = null;
      b.style.color = "";
      b.lastChild.style.transform = "";
    };
  } else if (action) {
    const b = button(action);
    if (id === "confirm") {
      b.setAttribute("aria-label", "Hold drone button, one second");
      b.onclick = (e) => {
        if (e.detail === 0) next();
      };
      b.onpointerdown = (e) => {
        b.setPointerCapture(e.pointerId);
        drag = performance.now();
        buzz();
      };
      b.onlostpointercapture = () => {
        drag = null;
        b.style.background = "";
      };
    }
    if (id === "place") b.setAttribute("aria-label", "Place drone at centre");
    if (id === "done") b.innerHTML = icon("M4 12l5 5 11-11") + action;
  }
  if (flight) {
    if (action) foot.lastChild.className = "panel secondary";
    function requestStop() {
      if (state === "unknown") show("reconnect");
      else if (!["land", "stop", "reconnect", "blocked"].includes(state)) show("stop");
    }
    const stop = button("Stop", requestStop, "primary stop");
    stop.innerHTML =
      '<svg width="16" height="16" aria-hidden="true"><rect width="16" height="16" rx="4" /></svg>Stop';
    stop.onpointerdown = () => {
      buzz(35);
      requestStop();
    };
  }
  guide.mount(id);
  if (id === "mission") {
    coverage = covered = 0;
    pose = null;
  }
  if (guide.active && (id === "ready" || fixed)) home = guide.home;
  draw(start);
}
function adjust(i, val) {
  const dir = i === 0 || i === 3 ? 1 : -1;
  edges[i] = dir * Math.max(-12, Math.min(main.clientWidth * 0.24, val * dir));
  draw(performance.now());
}
let dragAngle = 0,
  dragPitch = 0,
  dragZoom = 1;
const fingers = new Map();
function grip() {
  const [a, b] = fingers.values();
  if (!a) {
    released = performance.now();
    dragAngle = angle;
    dragPitch = pitch;
    dragZoom = zoom;
    drag = null;
    return;
  }
  drag = {
    x: a[0],
    y: a[1],
    angle,
    pitch,
    zoom,
    dist: b ? Math.hypot(a[0] - b[0], a[1] - b[1]) : 0,
  };
}
world.onpointerdown = (e) => {
  if (state === "place") {
    const rect = main.getBoundingClientRect(),
      x = (e.clientX - rect.left) / rect.width,
      y = (e.clientY - rect.top) / rect.height;
    if (y > 0.31 && y < 0.8) {
      home = [(x - 0.5) * 3, (y - 0.5) * 3 + 1.1];
      buzz();
      next();
    }
  } else if (screens[state][0] >= 3) {
    world.setPointerCapture(e.pointerId);
    fingers.set(e.pointerId, [e.clientX, e.clientY]);
    grip();
  }
};
world.onpointermove = (e) => {
  if (!fingers.has(e.pointerId)) return;
  fingers.set(e.pointerId, [e.clientX, e.clientY]);
  const [a, b] = fingers.values();
  if (b && drag.dist)
    zoom = Math.max(
      0.64,
      Math.min(2, (drag.zoom * Math.hypot(a[0] - b[0], a[1] - b[1])) / drag.dist),
    );
  else {
    angle = drag.angle + (a[0] - drag.x) * 0.009;
    pitch = drag.pitch + (a[1] - drag.y) * 0.004;
  }
  draw(performance.now());
};
world.onlostpointercapture = (e) => {
  fingers.delete(e.pointerId);
  grip();
};
function draw(now) {
  last = now;
  const w = main.clientWidth,
    h = main.clientHeight,
    x = w * 0.5;
  const [step, , , , base] = screens[state];
  const duration = guide.active && state === "explore" ? 13500 : base;
  const t = fixed ? 0.55 : Math.min(1, (now - start) / (duration || 5000));
  const phase = reduced || fixed ? 0 : now / 1200;
  const pair = step === 2 && state !== "place",
    map = state === "space",
    spin = step === 0;
  if (world.width !== w * 2 || world.height !== h * 2) {
    world.width = w * 2;
    world.height = h * 2;
  }
  if (guide.paint(phase, t)) {
    if (t === 1 && duration && !fixed) next();
    return;
  }
  let art = "";
  if (!fingers.size && released) {
    const decay = reduced ? 0 : Math.exp(-Math.max(0, now - released - 650) / 360);
    angle = dragAngle * decay;
    pitch = dragPitch * decay;
    zoom = 1 + (dragZoom - 1) * decay;
  }
  if (pair) {
    world.getContext("2d").clearRect(0, 0, w * 2, h * 2);
    if (state !== "missing")
      for (let i = 0; i < 3; i++) {
        const p = (phase * 0.55 + i / 3) % 1;
        art += `<circle cx="${x}" cy="${h * 0.5}" r="${w * (0.29 + 0.38 * p)}" opacity="${0.4 * (1 - p)}" stroke="#a7aca8" fill="none"/>`;
      }
    if (state === "joining")
      art += `<circle cx="${x}" cy="${h * 0.5}" r="${w * 0.42}" pathLength="100" stroke-dasharray="${t * 100} 100" stroke-linecap="round" transform="rotate(-90 ${x} ${h * 0.5})" stroke="#f5f4f0" stroke-width="3" fill="none"/>`;
    if (state === "confirm" && drag) {
      const p = Math.min(1, (now - drag) / 1000);
      $(".primary").style.background = "linear-gradient(90deg,#555958 " + p * 100 + "%,#2d3030 0)";
      if (p === 1) {
        buzz(25);
        next();
        return;
      }
    }
  } else {
    const flying = step === 3;
    if (state === "explore") {
      coverage = covered + ((resume || guide.again ? 1 : 0.63) - covered) * t;
      battery = Math.round(84 - (resume || guide.again ? 44 : 68) * t);
    }
    if (flying) pose = rehearsal(state, t, home, previous);
    const relative = flying ? pose.y / 1.32 : 0;
    const floor = flying ? guide.ground(pose.z) : 0;
    const altitude = guide.active
      ? relative * Math.min(1.32, Math.max(0, guide.limit / guide.unit - floor) * 0.76)
      : pose?.y;
    const model = flying ? { ...pose, y: floor + altitude } : null;
    const saved = state === "done";
    const follow = flying ? Math.min(1, pose.y / 1.32) : 0;
    const returning = ["low", "home"].includes(state);
    const blocked = state === "blocked";
    const pullback = returning ? Math.min(1, t * 5) : 0;
    const distance = returning ? Math.hypot(home[0] - pose.x, home[1] - pose.z) * pullback : 0;
    const yaw = map
      ? 0
      : angle +
        (flying
          ? 0.86 + 0.07 * Math.sin(phase * 0.24) - 0.12 * pose.z
          : (saved ? 0.74 : 0.55) +
            (saved && !reduced && !fixed
              ? 0.58 * Math.sin((now - entered) / 5800)
              : 0.07 * Math.sin(phase * 0.36)));
    const tilt = map
      ? Math.PI / 2
      : Math.min(1.4, Math.max(0.32, pitch + (flying ? 1.04 - 0.36 * follow : 0.65)));
    const width = 5.2 * Math.abs(Math.cos(yaw)) + 4.4 * Math.abs(Math.sin(yaw));
    const scale = map
      ? Math.min((w - 44) / 5.2, (h < 730 ? h * 0.372 : h * 0.43) / 4.4)
      : zoom *
        (flying
          ? h * (0.31 - 0.108 * follow - Math.min(0.06, distance * 0.03))
          : Math.min((w - 24) / width, (h * 0.38) / 6));
    const centre = flying ? [pose.x, model.y, pose.z] : [0, 1.15, 0];
    const focus = guide.focus();
    const middle = map
      ? h < 730
        ? h * 0.465
        : h * 0.475
      : flying
        ? h *
          (blocked
            ? 0.39
            : 0.51 -
              0.052 * follow -
              focus * (h < 730 ? 0.165 : 0.104) -
              Math.min(0.065, distance * 0.06))
        : h * (state === "swap" ? 0.445 : 0.485);
    const cx = flying
      ? w * (blocked ? 0.34 : 0.5 - 0.065 * follow) +
        (returning ? (home[1] - pose.z) * Math.sin(yaw) * scale * 0.47 * pullback : 0)
      : x;
    const orbit = state === "scanning" ? t * 2 * Math.PI : 0;
    const view = spin
      ? { eye: [0.34, 1.43, 1.21], tilt: 0.28, yaw: 0.53 + (reduced ? 0 : orbit), scale: w * 1.45 }
      : state === "place"
        ? { eye: [0.3, 1.47, 1.91], tilt: 1.12, yaw: 0.24, scale: w * 1.5 }
        : {};
    const project = renderRoom(world, {
      yaw,
      tilt,
      centre: !flying && guide.cloud ? [0, 0.24, 0] : centre,
      cloud: guide.cloud,
      scale: scale * 2,
      cx: cx * 2,
      cy: 2 * middle,
      fill: flying || (step === 4 && !saved) ? 0.58 + 0.42 * coverage : 1,
      ...view,
    });
    if (map) {
      const l = x - 2.6 * scale + edges[3],
        r = x + 2.6 * scale + edges[1],
        a = middle - 2.2 * scale + edges[0],
        b = middle + 2.2 * scale + edges[2];
      world.style.clipPath = `inset(${a}px ${w - r}px ${h - b}px ${l}px)`;
      const door = r - (r - l) * 0.21;
      const spot = project(home[0], 0, home[1]);
      art += `<path d="M${door + 24} ${b}H${r}V${a}H${l}V${b}H${door - 24}${doorways ? "" : "h48"}" stroke="#f5f4f0" stroke-width="2" fill="none"/>
        <g transform="translate(${spot})"><circle r="16" stroke="#f5f4f0" stroke-width="2" fill="#101515aa"/><path d="M-5 -6V6M5 -6V6M-5 0H5" stroke="#f5f4f0" stroke-width="2"/></g>`;
      if (doorways)
        art += `<g class="door" transform="translate(${door} ${b}) scale(1 ${h < 730 ? 0.58 : 1})" fill="none" stroke="#f5f4f0"><path d="M-24 0v42M24 0A48 48 0 0 1 -24 48" stroke-dasharray="3 3"/><path d="M-24 0v46M0 -8v26m-6 -6 6 6 6 -6" stroke-width="2.5"/></g>`;
      [
        [(l + r) / 2, a],
        [r, (a + b) / 2],
        [(l + r) / 2, b],
        [l, (a + b) / 2],
      ].forEach(([px, py], i) => {
        const s = $("#edges").children[i].style;
        s.left = px - 22 + "px";
        s.top = py - 22 + "px";
      });
    } else if (spin || state === "place") {
      art +=
        '<defs><linearGradient id="fade" x2="0" y2="1"><stop stop-color="#0e0f0f" stop-opacity=".95"/><stop offset=".47" stop-color="#0e0f0f" stop-opacity=".07"/><stop offset="1" stop-color="#0e0f0f" stop-opacity=".88"/></linearGradient></defs><rect width="100%" height="100%" fill="url(#fade)"/>';
      const radius = state === "place" ? 60 : 90;
      art += `<g transform="translate(${x} ${h * 0.5})" fill="none" stroke="#f5f4f0"><circle r="${radius}" opacity=".45"/><circle r="${radius}" stroke-width="4" pathLength="100" stroke-dasharray="${state === "scanning" ? 100 * t : 18} 100" stroke-linecap="round" transform="rotate(-90)"/>`;
      if (spin) art += '<path d="M-8 0h16M0 -8v16" stroke-width="2"/>';
      art += "</g>";
    } else if (flying) {
      art +=
        '<defs><linearGradient id="fade" x2="0" y2="1"><stop stop-color="#0e0f0f" stop-opacity=".94"/><stop offset=".24" stop-color="#0e0f0f" stop-opacity=".58"/><stop offset=".42" stop-color="#0e0f0f" stop-opacity=".08"/><stop offset=".6" stop-color="#0e0f0f" stop-opacity=".13"/><stop offset=".83" stop-color="#0e0f0f" stop-opacity=".84"/><stop offset="1" stop-color="#0e0f0f" stop-opacity=".98"/></linearGradient></defs><rect width="100%" height="100%" fill="url(#fade)"/>';
      art += aircraft({
        project,
        pose: model,
        yaw,
        tilt,
        scale,
        phase,
        state,
        home,
        boxOffset,
        ground: floor,
        homeY: guide.ground(home[1]),
      });
      if (state === "blocked") {
        const [bx, by] = project(pose.x, floor, pose.z);
        const box = $(".obstacle");
        box.style.left = bx - 32 + boxOffset + "px";
        box.style.top = by - 44 + "px";
      }
      const glyph = {
        lost: "M-5 -10h-5v5M5 -10h5v5M-5 10h-5v-5M5 10h5v-5M-11 -11l22 22",
        stop: "M-7 -7H7V7H-7Z",
        low: "M-11 -6H8V6H-11ZM12 -2v4M-7 -3v6",
        reconnect: "M-11 -3Q0 -14 11 -3M-7 2Q0 -5 7 2M-2 7Q0 5 2 7",
        unknown: "M-6 -5a6 6 0 1 1 9 5q-3 2 -3 4M0 9v1",
        lock: "M-5 -10h-5v5M5 -10h5v5M-5 10h-5v-5M5 10h5v-5M0 -2v4M-2 0h4",
      }[state];
      if (glyph)
        art += `<g transform="translate(${cx} ${middle - 68})"><circle r="21" fill="#171b1bea" stroke="#fff4"/><path d="${glyph}" fill="${state === "stop" ? "#f5f4f0" : "none"}" stroke="${["low", "lost", "unknown"].includes(state) ? "#ffcf87" : "#f5f4f0"}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></g>`;
      if ($("aside").style.display === "block")
        renderRoom($("#feed"), {
          cloud: guide.cloud,
          eye: [pose.x, model.y, pose.z],
          yaw: pose.bearing,
          tilt: 0.26,
          cx: 144,
          cy: 96,
          scale: 180,
        });
    }
  }
  overlay.innerHTML = art;
  if (state === "done" || state === "battery") {
    const badge = state === "done" ? "M-10 0l7 7 14-15" : "M-10 -6h18v12h-18zM12 -2v4M-6 0h5";
    overlay.innerHTML += `<g transform="translate(${x} ${h * 0.744})"><circle r="23" stroke="#ffffff38" fill="#1c1e1e"/><path d="${badge}" fill="none" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" stroke="#f5f4f0"/></g>`;
  }
  if ($(".stats")) {
    const p = state === "copy" || state === "scanning" ? t : state === "wifi" ? 1 : coverage;
    const text =
      state === "scanning"
        ? "Spin"
        : state === "copy"
          ? "USB-C"
          : state === "wifi"
            ? "On iPhone"
            : state === "swap"
              ? "Scanned"
              : (guide.active
                  ? (pose.y / 1.32) *
                    Math.min(
                      1.32 * guide.unit,
                      Math.max(0, guide.limit - guide.ground(pose.z) * guide.unit) * 0.76,
                    )
                  : pose.y
                ).toFixed(1) + " m";
    const percent = state === "copy" || state === "swap" || (flight && p > 0);
    $(".stats").innerHTML =
      `<span class="${state === "scanning" || state === "explore" ? "rec" : ""}">${text}</span>` +
      (percent ? `<span>${Math.round(p * 100)}%</span>` : "") +
      (flight
        ? `<span class="${battery <= 20 ? "low" : ""}">${icon("M2 7h17v10H2zM22 10v4M5 10v4" + (battery > 60 ? "M8 10v4M11 10v4M14 10v4" : battery > 20 ? "M8 10v4" : ""))}${battery}%</span>`
        : "");
    $("progress").value = p;
  }
  if (!fixed && state === "explore" && params.has("lose") && now - start >= 2500) {
    params.delete("lose");
    show("lost");
  } else if (t === 1 && duration && !fixed) next();
}
function tick(time) {
  if (!fixed && time - last > 60 && (!reduced || screens[state][4] || drag)) draw(time);
  requestAnimationFrame(tick);
}
const guide = missionGuide({ params, show, next, icon });
Object.assign(screens, guide.stages);
if (fixed) globalThis.inspectStage = guide.preview;
window.addEventListener("resize", () => draw(performance.now()));
window.onhashchange = () => show(location.hash.slice(1));
const first = location.hash.slice(1);
if (
  first &&
  (guide.stages[first] ||
    [
      "question",
      "offline",
      "accepted",
      "declined",
      "silent",
      "unanswered",
      "typed",
      "second",
      "complete",
      "grounds",
    ].includes(first))
)
  guide.preview(first);
else
  show(first || (params.has("unknown") ? "unknown" : params.has("classic") ? "spin" : "mission"));
requestAnimationFrame(tick);
document.addEventListener("visibilitychange", () => {
  if (
    document.hidden &&
    flight &&
    !["land", "stop", "unknown", "reconnect", "blocked"].includes(state)
  )
    show("stop");
});
