// Local phone storyboard. Only explicit view changes can move the room camera.
(() => {
  const root = document.querySelector("main"),
    params = new URLSearchParams(location.search);
  const still = params.has("still");
  const icons = {
    battery: "M2 6h17v12H2z M22 10v4 M6 10v4 M10 10v4",
    height: "M4 20h16 M12 16V3 M6 9l6-6 6 6",
    follow: "M3 9V4h5 M16 4h5v5 M21 15v5h-5 M8 20H3v-5 M9 12a3 3 0 1 1 6 0 3 3 0 1 1-6 0",
    room: "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10",
    camera: "M2 6h13v12H2z M15 10l7-4v12l-7-4",
    pause: "M8 5v14 M16 5v14",
    play: "M6 4l13 8-13 8Z",
    home: "M2 11l10-9 10 9 M5 9v12h5v-7h4v7h5V9",
    stop: "M6 4h12q2 0 2 2v12q0 2-2 2H6q-2 0-2-2V6q0-2 2-2",
    lost: "M3 8V3h5 M16 3h5v5 M21 16v5h-5 M8 21H3v-5 M3 3l18 18",
    warn: "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0 M12 7v6 M12 17h.1",
    check: "M4 12l5 5L20 6",
    time: "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0 M12 6v6l4 2",
  };
  function icon(name) {
    return `<svg aria-hidden="true" class="glyph g-${name}" viewBox="0 0 24 24"><path d="${icons[name]}"/></svg>`;
  }
  function button(action, text, mark = "", attrs = "") {
    return `<button type="button" data-action="${action}" ${attrs}>${mark ? icon(mark) : ""}<span>${text}</span></button>`;
  }
  const titles = {
    explore: "Scanning",
    paused: "Paused",
    lost: "Position lost",
    home: "Coming home",
    clear: "Holding",
    wait: "Waiting",
    stop: "Stopping",
    land: "Landing",
  };
  const requests = {
    pause: "Pause requested",
    resume: "Resume requested",
    home: "Return requested",
  };
  root.classList.toggle("large", params.has("large"));
  root.innerHTML = `
    <canvas aria-label="Room scan with unfinished grey surfaces"></canvas>
    <svg class="path" aria-hidden="true"></svg>
    <img class="feed" src="glide-camera.jpg" alt="Drone camera" hidden>
    <div class="wash"></div><header></header><div class="deck"></div>`;
  const canvas = root.querySelector("canvas"),
    svg = root.querySelector(".path");
  const room = new Image();
  room.src = "glide-room.jpg";
  root.prepend(room);
  room.hidden = true;
  const header = root.querySelector("header"),
    deck = root.querySelector(".deck");
  let view = "follow",
    flight,
    question,
    notice,
    pending,
    held,
    arrived,
    lost,
    timer;
  let project, scale;
  function frame() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight,
      d = devicePixelRatio;
    const whole = view === "room";
    scale = whole ? w / 7.25 : w / 4.04;
    const ox = whole ? w * 0.5 : w * 0.44 - 0.074 * scale;
    // Leave the landing ring above the compact card even on a short phone.
    const horizon = Math.min(0.435 * h, h - 265 - 1.23 * scale);
    const oy = whole ? h * 0.405 : horizon - 0.81 * scale;
    const camera = [w, h, d, scale, ox, oy, whole].join(",");
    if (!room.naturalWidth || canvas.dataset.camera === camera) return;
    canvas.dataset.camera = camera;
    canvas.width = w * d;
    canvas.height = h * d;
    const ctx = canvas.getContext("2d");
    ctx.scale(d, d);
    project = (x, y, z) => [
      ox + scale * (0.85 * x - 0.527 * z),
      oy + scale * (1.05 + 0.63 * (0.527 * x + 0.85 * z) - 0.777 * y),
    ];
    if (whole) {
      ctx.fillStyle = "#171919";
      ctx.fillRect(0, 0, w, h);
      ctx.beginPath();
      for (const p of [
        [-2.6, 2.8, -2.2],
        [2.6, 2.8, -2.2],
        [2.6, 0, -2.2],
        [2.6, 0, 2.2],
        [-2.6, 0, 2.2],
        [-2.6, 2.8, 2.2],
      ])
        ctx.lineTo(...project(...p));
      ctx.clip();
    }
    const side = 10.6 * scale;
    ctx.drawImage(room, ox - side / 2, oy + 1.2 * scale - side / 2, side, side);
  }
  function map(progress = 0, phase = 0.3) {
    if (!project) return;
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    const returning = flight === "home";
    const t = arrived ? 1 : progress;
    const pose = {
      x: 0.72 - 0.24 * t,
      y: flight === "land" ? 0.6 : 1.32,
      z: 1.02 + 0.53 * t,
      bearing: 0.29,
    };
    const [x, y] = project(pose.x, pose.y, pose.z);
    const aircraftSize = Math.max(80, scale * 1.35);
    const moving = returning || flight === "explore";
    let art = "";
    if (!lost) {
      const next = returning ? project(0.48, 0, 1.55) : project(1.72, 1.32, -0.54);
      const [nx, ny] = next;
      const size = Math.max(0.61, Math.min(1, scale / 65));
      const line = (d, planned) =>
        `<g fill="none" stroke-linecap="round" ${planned ? 'stroke-dasharray="5 6"' : ""}><path d="${d}" stroke="#0e0f0f99" stroke-width="${planned ? 6 : 4}"/><path d="${d}" stroke="${planned ? "#62fff1" : "#f5f4f0"}" stroke-width="${planned ? 3.5 : 1.8}"/></g>`;
      const start = project(-0.84, 1.32, 1.65);
      art += line(`M${start} Q${project(-0.95, 1.32, 2.11)} ${x} ${y}`, false);
      if (moving) {
        const [mx, my] = returning
          ? [x - scale * 0.84, y + scale * 0.39]
          : [x + scale * 1.07, y + scale * 0.26];
        art += line(`M${x} ${y} Q${mx} ${my} ${nx} ${ny}`, true);
        const f = 0.59;
        const arrow = [
          (1 - f) ** 2 * x + 2 * f * (1 - f) * mx + f * f * nx,
          (1 - f) ** 2 * y + 2 * f * (1 - f) * my + f * f * ny,
        ];
        const angle =
          (Math.atan2((1 - f) * (my - y) + f * (ny - my), (1 - f) * (mx - x) + f * (nx - mx)) *
            180) /
          Math.PI;
        art += `<g class="next" transform="translate(${next}) scale(${size})">
        <circle r="12" fill="#112729" stroke="#62fff1" stroke-width="2.5"/>
        ${returning ? '<path d="M-5 -6v12M5 -6v12M-5 0H5" stroke="white" stroke-width="2.4"/>' : '<circle r="4" fill="#62fff1"/>'}
        </g><path transform="translate(${arrow}) rotate(${angle}) scale(${size})" d="M-8 -8L10 0 -8 8 -4 0Z" fill="#62fff1" stroke="#102424" stroke-width="1.3"/>`;
      }
      art += globalThis.aircraft({
        project,
        pose,
        yaw: 0.555,
        tilt: Math.asin(0.63),
        scale: aircraftSize,
        phase,
        state: flight === "land" ? "land" : flight === "stop" ? "stop" : "explore",
        ground: 0,
      });
    } else
      art = `<g class="ghost" transform="translate(${x} ${y})">
      <circle r="19" stroke-dasharray="4 4" stroke="#f6f2e4bb" fill="#14212455" stroke-width="2"/>
      <text y="43" text-anchor="middle" fill="#eee" stroke="#15191ace" stroke-width="4" paint-order="stroke">Last seen</text></g>`;
    if (question) {
      const corners = [
        [1.16, 0.39],
        [2.56, 0.39],
        [2.56, 2.76],
        [1.16, 2.76],
      ].map(([u, v]) => project(u, v, -2.12));
      if (corners.every(([a, b]) => a < w && b > 0))
        art += `<polygon class="area" points="${corners.join(" ")}" fill="#ffe79730" stroke="#ffe5a9" stroke-width="2"/>`;
      else {
        const [a, b] = project(1.86, 1.58, -2.12);
        const right = w - 22,
          top = Math.min(
            y - 0.5 * scale - 43,
            Math.max(0.3 * h, y + ((b - y) * (right - x)) / (a - x)),
          );
        const angle = (Math.atan2(b - top, a - right) * 180) / Math.PI;
        art += `<g class="area" transform="translate(${right} ${top}) rotate(${angle})"><circle r="16" fill="#1d211fe3"/><path d="M-8 0H8M1 -7L8 0 1 7" fill="none" stroke="#ffe5a9" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></g>`;
      }
    }
    svg.innerHTML = art;
  }
  function views() {
    return `<nav aria-label="View">${["follow", "room", "camera"].map((name, i) => button(name, ["Follow", "Room", "Camera"][i], name, `aria-pressed="${view === name && !(lost && i === 0)}" ${lost && i === 0 ? "disabled" : ""}`)).join("")}</nav>`;
  }
  function panel() {
    if (question)
      return `<article><div class="summary"><div class="window"></div>
      <div class="offer">Scan window too?<div class="cost">${icon("battery")}<span>−6%<span class="unit"> battery</span></span></div></div></div>
      <div class="answers">${button("no", "No")}${button("yes", "Yes")}${button("mute", "Don’t ask")}</div></article>`;
    if (flight === "clear")
      return `<article>Clear to land?<div class="answers">${button("land", "Clear")}${button("wait", "Wait")}</div></article>`;
    return views();
  }
  function paint() {
    frame();
    map();
    root.dataset.flight = flight;
    root.dataset.view = view;
    root.querySelector(".feed").hidden = view !== "camera";
    const symbol = { lost: "lost", paused: "pause", home: "home" }[flight];
    const time = flight === "home" ? "~30 sec left" : flight === "explore" ? "~3 min left" : "";
    const feedback = pending ? requests[pending] : notice;
    header.innerHTML = `<div class="telemetry"><span>Simulated</span>
      ${lost ? "" : `<div class="height">${icon("height")}${flight === "land" ? "0.6" : "1.3"} m</div>`}
      <div>${icon("battery")}47%</div></div>
      <h1>${symbol ? icon(symbol) : ""}${titles[flight]}</h1>
      ${feedback ? `<div role="status" class="notice">${icon(pending ? "time" : notice === "Can't reach" ? "warn" : "check")}${feedback}</div>` : time ? `<div class="estimate">${icon("time")}${time}</div>` : ""}`;
    const resume = flight === "paused";
    const busy = lost || pending || !["explore", "home", "paused"].includes(flight);
    deck.innerHTML = `${panel()}<div class="actions">
      ${button(resume ? "resume" : "pause", resume ? "Resume" : "Pause", resume ? "play" : "pause", busy ? "disabled" : "")}
      ${button("home", "Come home", "home", busy || flight === "home" ? "disabled" : "")}
      </div>${button("stop", "Stop", "stop")}`;
  }
  function schedule() {
    if (still) return;
    if (notice)
      timer = setTimeout(() => {
        notice = "";
        paint();
        schedule();
      }, 2150);
    else if (flight === "home" || flight === "wait")
      timer = setTimeout(() => transition("clear"), flight === "home" ? 4200 : 5000);
    else if (flight === "stop") timer = setTimeout(() => transition("land"), 1400);
  }
  function transition(next) {
    clearTimeout(timer);
    if (next === "clear") arrived = true;
    pending = notice = "";
    question = false;
    flight = next;
    paint();
    schedule();
  }
  function reset() {
    clearTimeout(timer);
    const id = location.hash.slice(1);
    question = id === "question";
    notice = id === "refused" ? "Can't reach" : "";
    pending = "";
    lost = id === "lost";
    arrived = ["clear", "wait"].includes(id);
    held = "explore";
    view = ["room", "camera"].includes(id) ? id : "follow";
    flight = Object.hasOwn(titles, id) ? id : "explore";
    paint();
    schedule();
  }
  function act(name) {
    if (["follow", "room", "camera"].includes(name)) {
      view = name;
      paint();
    } else if (name === "stop") {
      if (!["stop", "land"].includes(flight)) transition("stop");
    } else if (["land", "wait"].includes(name)) transition(name);
    else if (["yes", "no", "mute"].includes(name)) {
      question = false;
      notice = { yes: "Window added", no: "Skipped", mute: "Questions off" }[name];
      paint();
      schedule();
    } else if (requests[name] && !pending) {
      clearTimeout(timer);
      pending = name;
      notice = "";
      question = false;
      paint();
      timer = setTimeout(() => {
        if (params.has("refuse")) {
          pending = "";
          notice = "Can't reach";
          paint();
          schedule();
        } else {
          if (name === "pause") held = flight;
          transition({ pause: "paused", resume: held, home: "home" }[name]);
        }
      }, 1250);
    }
  }
  root.addEventListener("pointerdown", (e) => {
    if (e.target.closest('[data-action="stop"]')) act("stop");
  });
  root.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b && !b.disabled) act(b.dataset.action);
  });
  addEventListener("keydown", (e) => {
    if (question && /^[yn]$/i.test(e.key)) act(e.key.toLowerCase() === "y" ? "yes" : "no");
  });
  addEventListener("resize", () => {
    frame();
    map();
  });
  addEventListener("hashchange", () => {
    if (location.hash === "#question" && flight === "explore" && !pending) {
      question = true;
      notice = "";
      paint();
    } else reset();
  });
  // The film steps the same projected aircraft at fixed time intervals.
  if (params.has("film")) window.drawFlightFrame = map;
  room.onload = () => {
    frame();
    map();
  };
  reset();
})();
