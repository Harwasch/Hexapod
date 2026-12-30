/* global renderRoom */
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
  land: [3, "Landing", null, "swap", 2100],
  stop: [3, "Stopping", null, "land", 1400],
  swap: [4, "Landed", "Copy files", "copy"],
  battery: [4, "Swap battery", "Continue", "searching"],
  copy: [4, "Copying files", null, "wifi", 3200],
  wifi: [4, "Waiting for Wi-Fi", null, "done", 2200],
  done: [4, "Saved", "Done", "spin"],
};
const params = new URLSearchParams(location.search);
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches || params.has("reduce");
const fixed = params.has("still");
if (params.has("large")) document.documentElement.style.setProperty("--type", 1.45);
if (reduced) document.getAnimations().forEach((a) => a.cancel());
const icon = (path) =>
  `<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`;
const edges = [0, 0, 0, 0];
let state,
  start,
  last = 0,
  doorways = false,
  angle = 0,
  coverage = 0.18,
  resume = false,
  flight = false,
  drag,
  home = [0.48, 1.55];
function buzz(ms = 10) {
  navigator.vibrate?.(ms);
}
function next() {
  if (state === "joining" && params.has("miss")) {
    params.delete("miss");
    show("missing");
    return;
  }
  if (state === "explore" && params.has("lose")) {
    params.delete("lose");
    show("lost");
    return;
  }
  if (state === "explore" && resume) {
    show("land");
    return;
  }
  if (state === "battery") resume = true;
  show(screens[state][3]);
}
function show(id) {
  if (!Object.hasOwn(screens, id)) return;
  state = id;
  start = performance.now();
  last = 0;
  drag = null;
  const [step, title, action] = screens[id];
  if (id === "spin") {
    home = [0.48, 1.55];
    coverage = 0.18;
    resume = false;
    angle = 0;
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
  $("aside").style.display = flight && id !== "launch" ? "block" : "none";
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
      },
      "panel",
    );
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", doorways);
    toggle.innerHTML += '<i class="switch"></i>';
  }
  if (flight || ["scanning", "copy", "wifi", "swap"].includes(id)) {
    foot.innerHTML = '<div class="stats"></div><progress aria-label="Progress" max="1"></progress>';
  }
  if (id === "swap" && !resume) button("Swap battery", () => show("battery"), "panel");
  if (id === "ready") {
    const b = button(action, () => {}, "slide");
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
    const stop = button("Stop", () => {
      if (!["land", "stop"].includes(state)) show("stop");
    });
    stop.innerHTML =
      '<svg width="16" height="16" aria-hidden="true"><rect width="16" height="16" rx="4" /></svg>Stop';
    stop.onpointerdown = () => {
      buzz(35);
      if (!["land", "stop"].includes(state)) show("stop");
    };
  }
  draw(start);
}
function adjust(i, val) {
  const dir = i === 0 || i === 3 ? 1 : -1;
  edges[i] = dir * Math.max(-12, Math.min(main.clientWidth * 0.24, val * dir));
  draw(performance.now());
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
  } else if (state !== "space") {
    world.setPointerCapture(e.pointerId);
    drag = [e.clientX, angle];
  }
};
world.onpointermove = (e) => {
  if (drag && world.hasPointerCapture(e.pointerId)) {
    angle = drag[1] + (e.clientX - drag[0]) * 0.01;
    draw(performance.now());
  }
};
world.onlostpointercapture = () => (drag = null);
function draw(now) {
  last = now;
  const w = main.clientWidth,
    h = main.clientHeight,
    x = w * 0.5,
    y = h * 0.475;
  const [step, , , , duration] = screens[state];
  const t = fixed ? 0.55 : Math.min(1, (now - start) / (duration || 5000));
  const phase = reduced || fixed ? 0 : now / 1200;
  const pair = step === 2 && state !== "place",
    map = state === "space",
    spin = step === 0;
  if (world.width !== w * 2 || world.height !== h * 2) {
    world.width = w * 2;
    world.height = h * 2;
  }
  let art = "";
  const scale = map ? Math.min((w - 74) / 5.2, h * 0.072) : Math.min(w * 0.127, h * 0.06);
  const yaw = map ? 0 : angle + 0.55 + 0.07 * Math.sin(phase * 0.36);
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
      $(".primary").style.background = "linear-gradient(90deg,#a7aca8 " + p * 100 + "%,#f5f4f0 0)";
      if (p === 1) {
        buzz(25);
        next();
        return;
      }
    }
  } else {
    if (state === "explore") coverage = (resume ? 0.63 : 0.22) + t * (resume ? 0.37 : 0.41);
    if (state === "launch" || state === "turn" || state === "lock") coverage = resume ? 0.63 : 0.18;
    const orbit = state === "scanning" ? t * 2 * Math.PI : 0;
    const view = spin
      ? { eye: [0.34, 1.43, 1.21], tilt: 0.28, yaw: 0.53 + (reduced ? 0 : orbit), scale: w * 1.45 }
      : state === "place"
        ? { eye: [0.3, 1.47, 1.91], tilt: 1.12, yaw: 0.24, scale: w * 1.5 }
        : {};
    const project = renderRoom(world, {
      yaw,
      tilt: map ? Math.PI / 2 : 0.65,
      scale: scale * 2,
      cx: w,
      cy: 2 * (map ? y : y + scale * 0.85),
      fill: flight || step === 4 ? 0.31 + 0.69 * coverage : 1,
      ...view,
    });
    if (map) {
      const l = x - 2.6 * scale + edges[3],
        r = x + 2.6 * scale + edges[1],
        a = y - 2.2 * scale + edges[0],
        b = y + 2.2 * scale + edges[2];
      art += `<rect x="${l}" y="${a}" width="${r - l}" height="${b - a}" stroke="#f5f4f0" stroke-width="2" fill="#f5f4f010"/>`;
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
    } else if (step === 3) {
      const a = coverage * 6.28,
        fly = flight && state !== "launch" && state !== "land";
      const [dx, dz] = fly ? [Math.sin(a) * 1.1, Math.cos(a) * 1.4] : home;
      const [px, py] = project(dx, fly ? 1.32 : 0.12, dz),
        [, ground] = project(dx, 0, dz);
      if (fly && state !== "lost") {
        const route = Array.from({ length: 32 }, (_, i) => {
          const b = a * (i / 31);
          return project(Math.sin(b) * 1.1, 0.03, Math.cos(b) * 1.4).join(",");
        });
        art += `<polyline points="${route.join(" ")}" stroke="#f5f4f0" stroke-width="1.5" stroke-linecap="round" stroke-dasharray="2 5" fill="none"/>
        <path transform="translate(${px} ${py}) rotate(${state === "turn" && !reduced ? t * 360 : -35})" d="M0 0L-44 -64Q0 -92 44 -64Z" fill="#f5f4f033"/>`;
      }
      art += `<path d="M${px} ${py}V${ground}" stroke="#fff" stroke-dasharray="3 3"/><g transform="translate(${px} ${py})"><circle r="26" fill="#0e0f0f50" stroke="#fff7"/><circle r="16" fill="#f5f4f0"/><path d="M0 -10L8 8 0 5 -8 8Z" transform="rotate(${state === "turn" && !reduced ? t * 360 : -35})" fill="#0e0f0f"/></g>`;
      if (fly || state === "land")
        renderRoom($("#feed"), {
          eye: [dx, 1.32, dz],
          yaw: 0.58 + 0.22 * Math.sin(phase),
          tilt: 0.26,
          cx: 144,
          cy: 96,
          scale: 180,
          fill: 1,
        });
    }
  }
  overlay.innerHTML = art;
  if (state === "done" || state === "battery") {
    const badge = state === "done" ? "M-10 0l7 7 14-15" : "M-10 -6h18v12h-18zM12 -2v4M-6 0h5";
    overlay.innerHTML += `<g transform="translate(${x} ${h * 0.694})"><circle r="23" stroke="#ffffff38" fill="#1c1e1e"/><path d="${badge}" fill="none" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" stroke="#f5f4f0"/></g>`;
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
              : state === "launch"
                ? "Ready"
                : "1.3 m";
    $(".stats").innerHTML =
      `<span class="${state === "scanning" || state === "explore" ? "rec" : ""}">${text}</span><span>${Math.floor(p * 100)}%</span>` +
      (flight
        ? "<span>" +
          icon("M2 7h17v10H2zM22 10v4") +
          (["land", "low"].includes(state) ? 16 : 84) +
          "%</span>"
        : "");
    $("progress").value = p;
  }
  if (t === 1 && duration && !fixed) next();
}
function tick(time) {
  if (!fixed && time - last > 60 && (!reduced || screens[state][4] || drag)) draw(time);
  requestAnimationFrame(tick);
}
window.addEventListener("resize", () => draw(performance.now()));
window.onhashchange = () => show(location.hash.slice(1));
show(location.hash.slice(1) || "spin");
requestAnimationFrame(tick);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && flight && state !== "land" && state !== "stop") show("stop");
});
