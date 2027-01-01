// Local storyboards only. Nothing connects to a flight controller.
(() => {
  const root = document.querySelector(".study");
  const params = new URLSearchParams(location.search);
  const web = params.has("web");
  const pair = params.get("screen") === "b";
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
    ask: "M2 12h1 M7 7v10 M12 3v18 M17 7v10 M21 12h1",
    time: "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0 M12 6v6l4 2",
  };
  function icon(name) {
    return `<svg aria-hidden="true" class="glyph g-${name}" viewBox="0 0 24 24"><path d="${icons[name]}"/></svg>`;
  }
  function button(action, text, mark = "", attrs = "") {
    return `<button type="button" data-action="${action}" ${attrs}>${mark ? icon(mark) : ""}<span>${text}</span></button>`;
  }
  const titles = {
    explore: "Scanning sofa wall",
    paused: "Paused",
    home: "Coming home",
    lost: "Position lost",
    closer: "Scanning closer",
    stop: "Stopping",
    clear: "Holding",
    land: "Landing",
    wait: "Waiting",
  };
  const requests = {
    pause: "Pause requested",
    home: "Return requested",
    closer: "Scan requested",
    resume: "Resume requested",
  };
  const accepted = { pause: "paused", home: "home", closer: "closer", resume: "explore" };
  let firstFrame, refusedSpot, arrived, flight, card, notice, pending, view, point, timer, missing;
  function reset() {
    let id = location.hash.slice(1) || (web ? "question" : "explore");
    if (web && ["clear", "tap", "wait"].includes(id)) id = "explore";
    clearTimeout(timer);
    pending = "";
    firstFrame = id === "explore";
    point = null;
    missing = id === "lost";
    refusedSpot = id === "refused";
    arrived = ["clear", "wait"].includes(id);
    view = missing || id === "question" || pair ? "room" : "follow";
    flight = Object.hasOwn(titles, id) ? id : "explore";
    card = ["question", "tap", "clear"].includes(id) ? id : "";
    notice = id === "refused" ? "Can't reach" : "";
    paint();
  }
  const live = '<span class="live">Live</span>';
  function status() {
    const time = flight === "home" ? "~30 sec left" : "~3 min left";
    const estimate = ["explore", "closer", "home"].includes(flight) && !missing;
    const symbol = missing
      ? "lost"
      : flight === "paused"
        ? "pause"
        : flight === "home"
          ? "home"
          : "";
    return `<div class="activity" role="status"><h1>${symbol ? icon(symbol) : ""}<span>${titles[flight]}</span></h1>
  ${estimate ? `<div class="estimate">${icon("time")}<span>${time}</span></div>` : ""}</div>`;
  }
  function controls() {
    const resume = flight === "paused";
    const disabled =
      missing || pending || !["explore", "closer", "paused"].includes(flight) ? "disabled" : "";
    return `<div class="controls">
    ${button(resume ? "resume" : "pause", resume ? "Resume" : "Pause", resume ? "play" : "pause", disabled)}
    ${button("home", "Come home", "home", disabled)}
    ${button("stop", "Stop", "stop")}
    </div>`;
  }
  function prompt() {
    if (card === "question")
      return `<article>
    <div class="summary"><div class="window"></div><div><strong>Scan window too?</strong>
    <div class="cost">${icon("battery")}<span>−6% battery</span></div></div>${web ? "" : icon("ask")}</div>
    <div class="answers">${button("no", "Not now")}${button("yes", "Scan it too")}${button("mute", "Don’t ask")}</div></article>`;
    if (card === "tap")
      return `<article><strong>Scan closer here?</strong><div class="answers">${button("cancel", "Cancel")}${button("closer", "Scan closer")}</div></article>`;
    if (card === "clear")
      return `<article class="clear"><strong>Clear to land?</strong><div class="answers">${button("land", "Clear")}${button("wait", "Wait")}</div></article>`;
    return "";
  }
  function paint() {
    const camera = view === "camera";
    const frozen =
      !firstFrame ||
      still ||
      params.has("reduce") ||
      flight !== "explore" ||
      card ||
      notice ||
      pending ||
      view === "camera";
    firstFrame = false;
    root.className = [
      "study",
      pair ? "pair" : "glide",
      web ? "site" : "pilot",
      params.has("large") ? "big" : "",
      missing ? "missing" : "",
      camera ? "cameraView" : "",
      card ? "asking" : "",
      card === "question" ? "offer" : "",
      !frozen ? "arriving" : "",
    ].join(" ");
    root.dataset.flight = flight;
    const modes = ["follow", "room", "camera"]
      .map((name, i) =>
        button(
          name,
          ["Follow", "Room", "Camera"][i],
          name,
          `aria-pressed="${view === name}" ${missing && name === "follow" ? "disabled" : ""}`,
        ),
      )
      .join("");
    root.innerHTML = `
    ${web ? `<div class="place"><strong>Living room</strong>${live}</div>` : ""}
    <div class="instruments"><span class="sim">Simulated</span>
    ${missing ? "" : `<div class="heightValue">${icon("height")}<span>${flight === "land" ? "0.6" : "1.3"} m</span></div>`}
    <div>${icon("battery")}<span>47%</span></div></div>
    ${status()}
    <div class="picture">${web ? "" : live}</div>
    <div class="space"><div class="model"><img src="cutaway.png" alt="Room scan with unfinished grey mesh by the window" />
      ${!frozen ? '<img class="before" src="partial.png" alt="">' : ""}</div>
      <svg class="route" aria-hidden="true"></svg>
      ${!web && !camera && !missing && flight === "explore" && !notice && !pending && (!card || card === "tap") ? '<button class="pick" data-action="pick" aria-label="Choose a spot"></button>' : ""}
    </div>
    <nav aria-label="View">${modes}</nav>
    ${prompt()}
    ${web ? "" : controls()}
    ${notice || pending ? `<div class="notice" role="status">${icon(pending ? "time" : notice === "Can't reach" ? "warn" : "check")}<span>${pending ? requests[pending] : notice}</span></div>` : ""}
  `;
    draw();
  }
  function draw() {
    const space = root.querySelector(".space"),
      model = space.querySelector(".model"),
      svg = space.querySelector(".route");
    const note = root.querySelector(".notice");
    if (note) note.style.top = space.offsetTop + 6 + "px";
    const w = space.clientWidth,
      h = space.clientHeight;
    const wide = web && innerWidth >= 900;
    const follow = view === "follow";
    const framing = card === "question" && !wide && h < 320 && !follow;
    const returning = flight === "home";
    // Frame the proposed window and current position together on short screens.
    // During the return leave space below the aircraft for the landing ring.
    let scale = Math.min(w / 6.95, h / 6.43),
      cx = 0,
      cy = 0;
    if (framing) {
      scale = Math.min(w / 5.22, h / 3.47);
      cx = 0.93;
      cy = -0.42;
    } else if (follow) {
      scale = Math.min(w / 4.18, h / 3.64);
      cx = 0.15;
      cy = returning || arrived ? 1.05 : 0.31;
    }
    // Keep a tapped surface in frame as the confirmation takes space.
    if (point && (card === "tap" || pending === "closer" || refusedSpot || flight === "closer")) {
      const fit = (value, center, extent) =>
        Math.max(value - extent, Math.min(center, value + extent));
      cx = fit(point[0], cx, (w / 2 - 22) / scale);
      cy = fit(point[1], cy, (h / 2 - 22) / scale);
    }
    const originX = w * 0.5 - cx * scale,
      originY = h * 0.5 - cy * scale;
    Object.assign(model.style, {
      width: 7.2 * scale + "px",
      left: originX + "px",
      top: originY + "px",
    });
    const project = (x, y, z) => [
      originX + scale * (0.85 * x - 0.527 * z),
      originY + scale * (1.05 + 0.63 * (0.527 * x + 0.85 * z) - 0.777 * y),
    ];
    const pose = {
      x: arrived ? 0.48 : 0.72,
      y: flight === "land" ? 0.6 : 1.32,
      z: arrived ? 1.55 : 1.02,
      bearing: 0.29,
    };
    const [x, y] = project(pose.x, pose.y, pose.z);
    const aircraftSize = Math.max(56, Math.min(90, scale * 1.62), scale * 1.3);
    const moving = returning || flight === "explore";
    let art = "";
    if (!missing && view !== "camera") {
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
        phase: 0.3,
        state: flight === "land" ? "land" : flight === "stop" ? "stop" : "explore",
        ground: 0,
      });
    }
    if (card === "question" && view !== "camera") {
      const corners = [
        [1.16, 0.39],
        [2.56, 0.39],
        [2.56, 2.76],
        [1.16, 2.76],
      ].map(([u, v]) => project(u, v, -2.12));
      art += `<polygon points="${corners.join(" ")}" stroke="#fff5ca" stroke-width="2.5" fill="#ffe79730"/>`;
    }
    if (card === "tap" || pending === "closer" || refusedSpot || flight === "closer") {
      const p = point
        ? [originX + point[0] * scale, originY + point[1] * scale]
        : project(-1.32, 0.72, -1.2);
      const pos = p;
      if (view !== "camera")
        art += `<g class="spot" transform="translate(${pos}) scale(${Math.min(1, scale / 51)})" stroke="#ffe0a5" stroke-width="2.6" stroke-linecap="round"><path fill="none" d="M-16 -7v-9h9 M7 -16h9v9 M16 7v9h-9 M-7 16h-9v-9"/>${refusedSpot ? '<circle r="12" fill="#231911"/><path d="M-4 -4L4 4M-4 4L4 -4"/>' : '<circle r="3" fill="#ffe0a5"/>'}</g>`;
    }
    svg.innerHTML = art;
    const pick = space.querySelector(".pick");
    if (!pick) return;
    const boundary = [
      [-2.6, 2.8, -2.2],
      [2.6, 2.8, -2.2],
      [2.6, 0, -2.2],
      [2.6, 0, 2.2],
      [-2.6, 0, 2.2],
      [-2.6, 2.8, 2.2],
    ];
    pick.style.clipPath =
      "polygon(" +
      boundary
        .map((v) =>
          project(...v)
            .map((n) => n + "px")
            .join(" "),
        )
        .join(",") +
      ")";
    pick.onclick = (e) => {
      refusedSpot = false;
      const rect = pick.getBoundingClientRect();
      point = e.detail
        ? [(e.clientX - rect.x - originX) / scale, (e.clientY - rect.y - originY) / scale]
        : null;
      card = "tap";
      notice = "";
      paint();
    };
  }
  function transition(to) {
    flight = to;
    refusedSpot = false;
    if (to === "clear") arrived = true;
    card = to === "clear" ? "clear" : "";
    pending = notice = "";
    paint();
    if (still) return;
    if (to === "home") timer = setTimeout(() => transition("clear"), 4200);
    if (to === "wait") timer = setTimeout(() => transition("clear"), 5000);
    if (to === "stop") timer = setTimeout(() => transition("land"), 1400);
  }
  function clearNotice() {
    if (still) return;
    timer = setTimeout(() => {
      notice = "";
      refusedSpot = false;
      paint();
    }, 2500);
  }
  function act(action) {
    if (["follow", "room", "camera"].includes(action)) {
      view = action;
      paint();
      return;
    }
    if (action === "pick") return;
    if (web && !["yes", "no", "mute"].includes(action)) return;
    if (action === "stop") {
      if (["stop", "land"].includes(flight)) return;
      clearTimeout(timer);
      transition("stop");
      return;
    }
    if (["land", "wait"].includes(action)) {
      transition(action);
      return;
    }
    if (["no", "yes", "mute", "cancel"].includes(action)) {
      card = "";
      notice =
        action === "cancel"
          ? ""
          : web
            ? "Sent"
            : { no: "Skipped", yes: "Window added", mute: "Questions off" }[action];
      paint();
      if (notice) clearNotice();
      return;
    }
    if (!Object.hasOwn(requests, action) || pending) return;
    clearTimeout(timer);
    card = "";
    notice = "";
    refusedSpot = false;
    pending = action;
    paint();
    timer = setTimeout(() => {
      if (params.has("refuse")) {
        refusedSpot = pending === "closer";
        pending = "";
        notice = "Can't reach";
        paint();
        clearNotice();
      } else transition(accepted[action]);
    }, 1250);
  }
  root.addEventListener("pointerdown", (e) => {
    if (e.target.closest('[data-action="stop"]')) act("stop");
  });
  root.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b && !b.disabled) act(b.dataset.action);
  });
  window.addEventListener("keydown", (e) => {
    if (!web && card === "question" && /^[yn]$/i.test(e.key))
      act(e.key.toLowerCase() === "y" ? "yes" : "no");
  });
  window.addEventListener("resize", draw);
  window.addEventListener("hashchange", reset);
  document.fonts.ready.then(draw);
  reset();
})();
