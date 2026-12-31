/* global makePlace, renderRoom */
// UI rehearsal only. The examples, answers, time and costs are simulated locally.
function missionGuide({ params, show, next, icon }) {
  const $ = (s) => document.querySelector(s);
  const main = $("main"),
    foot = $("footer"),
    scene = $("#world"),
    overlay = $("#overlay"),
    edges = $("#edges");
  const stages = {
    mission: [0, "Mission"],
    listening: [0, "Listening", null, "thinking", 2300],
    thinking: [0, "Thinking", null, "outline", params.has("slow") ? 8000 : 1600],
    unclear: [0, "Not understood"],
    draw: [1, "Draw edge"],
    walk: [1, "Walk edge", null, "outline", 5000],
    outline: [1, "Review"],
    volume: [1, "Review"],
    wires: [1, "Overhead wires?"],
    confirmed: [1, "Confirmed"],
    landed: [4, "Landed"],
    remaining: [1, "Next battery"],
  };
  const sites = {
    property: {
      example: "Scan the house and west barn",
      unit: 18,
      depth: 2.44,
      error: 1.8,
      limit: 18,
      extra: "East barn",
      cost: 12,
      areas: [
        ["House", [-2.35, -0.06, 0.67, 1.52]],
        ["West barn", [-2.25, -1.8, -0.32, -0.18]],
        ["Wires", [-2.53, 1.77, 2.53, 2.39]],
      ],
      found: [0.29, -1.99, 2.13, -0.36],
      home: [0.16, 1.24],
      picture: [1.18, 0.43, -1.23],
    },
    factory: {
      example: "Scan the northwest corner",
      unit: 110 / 5.2,
      depth: 1.56,
      error: 1.2,
      limit: 9,
      extra: "Presses",
      cost: 9,
      areas: [
        ["Shelves", [-2.49, -1.49, -1.18, -0.14]],
        ["Aisle", [-1.12, -1.49, -0.19, -0.14]],
        ["Crane", [-2.5, -0.47, 2.5, -0.19]],
      ],
      found: [0.28, -1.45, 2.48, -0.57],
      home: [-0.14, 0.09],
      picture: [1.3, 0.18, -0.9],
    },
    room: {
      example: "Scan the sofa and tables",
      unit: 1,
      depth: 2.2,
      error: 0.08,
      limit: 2.4,
      extra: "Window",
      cost: 6,
      areas: [
        ["Sofa", [-2.52, -1.57, -1.24, 1.64]],
        ["Tables", [-1.16, -1.05, 0.65, 1.23]],
        ["Plant", [1.38, 0.32, 2.55, 1.64]],
      ],
      found: [0.19, -2.09, 2.41, -1.17],
      home: [0.48, 1.55],
      picture: [1.46, 1, -1.75],
    },
  };
  let kind = params.has("property") ? "property" : params.has("factory") ? "factory" : "room";
  let site,
    cloud,
    areas,
    limit,
    selected,
    source,
    locked,
    shown,
    question,
    answer,
    asked,
    muted,
    again,
    wireCheck;
  let askedAt = 0,
    finishedAt = 0,
    layout,
    interrupted = false,
    deadline;
  let words = "",
    active = false,
    mode,
    project,
    unproject,
    drag,
    walked = 0;
  const amber = "#ffcf87",
    ink = "#f5f4f0";
  const mic = icon("M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 10v2a7 7 0 0 0 14 0v-2M12 19v3");
  const wave = '<i class="wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></i>';
  function reset(place) {
    if (place !== kind || !site) cloud = place === "room" ? undefined : makePlace(place);
    kind = place;
    site = sites[place];
    limit = site.limit;
    selected = 0;
    areas = structuredClone(site.areas);
    interrupted = false;
    locked = shown = answer = null;
    muted = asked = again = wireCheck = false;
    source = place === "property" ? "parcel" : place === "factory" ? "plan" : "spin";
  }
  function element(parent, tag, cls, text) {
    const node = document.createElement(tag);
    node.className = cls;
    if (text) node.textContent = text;
    parent.append(node);
    return node;
  }
  function button(parent, name, fn, cls = "panel secondary") {
    const node = element(parent, "button", cls, name);
    node.type = "button";
    node.onclick = fn;
    return node;
  }
  function label(node, text) {
    node.setAttribute("aria-label", text);
    return node;
  }
  function announce(message) {
    $("#announce").textContent = message;
  }
  function repaint() {
    show(mode);
  }
  const rect = ([l, t, r, b], margin = 0) => [
    [l + margin, t + margin],
    [r - margin, t + margin],
    [r - margin, b - margin],
    [l + margin, b - margin],
  ];
  const avoid = (a) => a[0] === site.areas[2][0];
  const extent = () => [-2.6, -site.depth, 2.6, site.depth];
  const batteries = () =>
    again
      ? 1
      : areas[0][0] === "Grounds"
        ? 2
        : areas.filter((a) => !avoid(a) && a[0] !== site.extra).length;
  // All values that determine the review belong to the snapshot, including units and exclusions.
  function snapshot() {
    const proposal = ([name, bounds]) => ({
      id: kind + "/" + name,
      name,
      source:
        name === "My area"
          ? source
          : name === site.extra
            ? "found"
            : kind === "property"
              ? "parcel"
              : kind === "factory"
                ? "plan"
                : "spin",
      outline: rect(bounds).map((p) => p.map((v) => v * site.unit)),
      error: site.error,
    });
    return JSON.stringify({
      kind,
      detail: "standard",
      order: areas.filter((a) => !avoid(a)).map((a) => proposal(a).id),
      scan: areas.filter((a) => !avoid(a)).map(proposal),
      mayFly: [proposal([kind, extent()])],
      avoid: areas.filter(avoid).map(proposal),
      launches: [
        [site.home[0] * site.unit, ground(site.home[1]) * site.unit, site.home[1] * site.unit],
      ],
      heightLimit: limit,
      batteries: batteries(),
      wireCheck,
    });
  }
  function edit() {
    locked = null;
    if (mode === "confirmed") show(again ? "remaining" : "outline");
  }
  function confirm() {
    if (shown !== snapshot()) {
      edit();
      repaint();
      return;
    }
    locked = shown;
    show("confirmed");
  }
  const checked = () => locked !== null && snapshot() === locked;
  function submit() {
    words = $("#instruction").value.trim();
    if (words) show("thinking");
  }
  function match() {
    if (params.has("slow") || params.has("offline")) return false;
    if (/^scan my (entire )?property[.!]?$/i.test(words)) {
      reset("property");
      areas = [["Grounds", [-2.47, -2.31, 2.47, 1.58]], areas[2]];
      return true;
    }
    if (/^scan the northwest corner of the factory[.!]?$/i.test(words)) {
      reset("factory");
      return true;
    }
    const place = Object.keys(sites).find(
      (key) => sites[key].example.toLowerCase() === words.toLowerCase().replace(/[.!]$/, ""),
    );
    if (place) {
      reset(place);
      return true;
    }
    return false;
  }
  function entry() {
    const row = element(foot, "form", "request");
    row.onsubmit = (e) => {
      e.preventDefault();
      submit();
    };
    if (mode === "listening") {
      row.innerHTML = wave;
      label(
        button(row, "", () => next(), "round send"),
        "Finish speaking",
      ).innerHTML = icon("M6 6h12v12H6Z");
      return;
    }
    const field = element(row, "textarea", "");
    field.rows = 1;
    field.id = "instruction";
    field.placeholder = site.example;
    field.value = words;
    field.maxLength = 120;
    field.enterKeyHint = "send";
    field.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        submit();
      }
    };
    label(field, "Scan request");
    if (mode === "thinking") {
      field.readOnly = true;
      element(row, "i", "thinking");
      return;
    }
    label(
      button(row, "", () => show("listening"), "round speak"),
      "Speak mission",
    ).innerHTML = mic;
    const send = label(button(row, "", submit, "round send"), "Review request");
    send.innerHTML = icon("M12 20V4M5 11l7-7 7 7");
    field.oninput = () => {
      send.hidden = !field.value.trim();
      if (!CSS.supports("field-sizing", "content")) {
        field.style.height = "auto";
        field.style.height = field.scrollHeight + "px";
      }
    };
    field.oninput();
  }
  function manual(type) {
    reset(kind);
    source = type === "draw" ? "drawn" : "walked";
    areas = [["My area", [-1.9, -site.depth * 0.78, 0.1, 0.1]], areas[2]];
    walked = 0;
    show(type);
  }
  function photo(canvas, view, scale, centre, yaw, tilt) {
    return renderRoom(canvas, {
      cloud,
      centre,
      scale: scale * 2,
      cx: view[0] * 2,
      cy: view[1] * 2,
      yaw,
      tilt,
    });
  }
  function ground(z) {
    return active && kind === "property" ? -0.105 * z : 0;
  }
  function projectView(canvas, x, y, k, yaw, pitch) {
    photo(canvas, [x, y], k, [0, 0, 0], yaw, pitch);
    const c = Math.cos(yaw),
      s = Math.sin(yaw),
      u = Math.sin(pitch),
      v = Math.cos(pitch);
    const slope = kind === "property" ? 0.105 * v : 0;
    project = ([a, b], dy = 0) => [
      x + k * (a * c - b * s),
      y + k * (a * s * u + b * (c * u + slope) - v * dy),
    ];
    unproject = ([px, py]) => {
      const a = (px - x) / k,
        b = (py - y) / k;
      const z = (c * b - a * s * u) / (u + c * slope);
      return [(a + s * z) / c, z];
    };
  }
  function path(bounds, margin = 0, dy = 0) {
    return (
      "M" +
      rect(bounds, margin)
        .map((p) => project(p, dy))
        .join("L") +
      "Z"
    );
  }
  function tag(x, y, txt, color) {
    return `<g transform="translate(${x} ${y})"><circle r="12" fill="#151819e8" stroke="${color}" stroke-width="1.5"/><text y="5" fill="${color}" text-anchor="middle" font-weight="600">${txt}</text></g>`;
  }
  function outlines() {
    const e = site.error / site.unit;
    const fly = path(extent()),
      inside = path(extent(), e);
    let art = `<defs><pattern id="hatch" width="7" height="7" patternTransform="rotate(40)" patternUnits="userSpaceOnUse"><rect width="2.4" height="7" fill="${amber}" opacity=".8"/></pattern></defs>
    <path d="${fly + inside}" fill="#fff8" fill-rule="evenodd" stroke="#fffc" stroke-width=".9" stroke-dasharray="3 3"/>`;
    areas.forEach((area, i) => {
      const [, b] = area,
        no = avoid(area),
        focus = i === selected,
        color = no ? amber : ink;
      const [l, t, r, bt] = b;
      const outer = path(b),
        inner = path(b, no ? -e : e);
      if (mode === "volume") {
        const top = limit / site.unit;
        const high =
          "M" +
          rect(b)
            .map((p) => project(p, top - ground(p[1])))
            .join("L") +
          "Z";
        art += `<path d="${high}" fill="${color}" fill-opacity=".08" stroke="${color}" stroke-dasharray="3 3"/>`;
        for (const p of rect(b))
          art += `<path d="M${project(p)}L${project(p, top - ground(p[1]))}" stroke="${color}" opacity=".65"/>`;
      }
      if (mode === "walk" && !no) {
        art += `<path d="${outer}" pathLength="1" stroke-dasharray="${walked} 1" fill="none" stroke="${ink}" stroke-width="3"/>`;
        return;
      }
      art += `<path d="${outer + inner}" fill="${color}" fill-opacity=".5" fill-rule="evenodd"/>
        <path d="${outer}" stroke="${color}" stroke-width="1" stroke-dasharray="4 3" fill="none"/>
        <path d="${inner}" stroke="${color}" stroke-width="${focus ? 2.4 : 1.6}" fill="${no ? "url(#hatch)" : color}" fill-opacity="${no ? 0.92 : focus ? 0.21 : 0.1}"/>`;
      art += tag(...project([(l + r) / 2, (t + bt) / 2]), no ? "×" : i + 1, color);
    });
    art += tag(...project(site.home), "H", ink);
    return art;
  }
  function renderMap() {
    const w = main.clientWidth;
    const three = mode === "volume",
      yaw = three ? 0.49 : 0,
      tilt = three ? 0.69 : Math.PI / 2;
    const top = $("h1").getBoundingClientRect().bottom - main.getBoundingClientRect().top + 13;
    const bottom = foot.offsetTop - 11;
    const key = [w, main.clientHeight, top, bottom].join();
    if (layout === key) {
      if (mode === "walk") updateMap();
      return;
    }
    layout = key;
    const width = 5.2 * Math.cos(yaw) + 2 * site.depth * Math.sin(yaw);
    // Reserve the projected back wall above the floor in the furnished cutaway.
    const room = kind === "room";
    const height = three ? (room ? 6.35 : 5.65) : site.depth * 2;
    const k = Math.min((w - 46) / width, Math.max(1, bottom - top) / height);
    projectView(
      scene,
      w / 2,
      (top + bottom) / 2 + (three ? k * (room ? 1.08 : 0.42) : 0),
      k,
      yaw,
      tilt,
    );
    updateMap();
  }
  function updateMap() {
    overlay.innerHTML = outlines();
    const corners = rect(areas[selected][1]).map((p) => project(p));
    edges.querySelectorAll("button").forEach((handle, i) => {
      const [a, b] = [corners[i], corners[(i + 1) % 4]];
      handle.style.left = (a[0] + b[0]) / 2 - 22 + "px";
      handle.style.top = (a[1] + b[1]) / 2 - 22 + "px";
      handle.style.rotate = Math.atan2(b[1] - a[1], b[0] - a[0]) + "rad";
      const value = areas[selected][1][(i + 1) % 4] * site.unit;
      handle.setAttribute("role", "slider");
      handle.setAttribute("aria-valuenow", value.toFixed(2));
      handle.setAttribute("aria-valuemin", (-extent()[2 + ((i + 1) % 2)] * site.unit).toFixed(2));
      handle.setAttribute("aria-valuemax", (extent()[2 + ((i + 1) % 2)] * site.unit).toFixed(2));
      handle.setAttribute("aria-valuetext", value.toFixed(2) + " metres");
      label(
        handle,
        areas[selected][0] +
          ", " +
          ["North", "East", "South", "West"][i] +
          " edge, " +
          value.toFixed(2) +
          " metres",
      );
    });
    label(
      scene,
      (mode === "volume" ? "3D" : "Map") +
        ", H marks launch. " +
        areas
          .map(([name], i) => (avoid(areas[i]) ? "Avoid " + name : i + 1 + " " + name))
          .join(", ") +
        ". Outline error plus or minus " +
        site.error +
        " metres.",
    );
    shown = snapshot();
  }
  function move(i, value) {
    const bounds = areas[selected][1],
      axis = i % 2,
      limits = extent();
    const min = Math.max(0.28, (site.error / site.unit) * 2 + 0.1);
    bounds[i] = Math.max(
      i < 2 ? limits[i] : bounds[axis] + min,
      Math.min(i < 2 ? bounds[axis + 2] - min : limits[i], value),
    );
    // People can widen the hatched margin without erasing a mapped obstacle.
    if (avoid(areas[selected])) {
      const required = site.areas[2][1][i];
      bounds[i] = i < 2 ? Math.min(bounds[i], required) : Math.max(bounds[i], required);
    }
    if (avoid(areas[selected]) && kind === "property") {
      wireCheck = false;
      if (mode !== "wires") foot.querySelector(".primary").textContent = "Check wires";
    }
    edit();
    updateMap();
  }
  function local(e) {
    const r = main.getBoundingClientRect();
    return unproject([e.clientX - r.left, e.clientY - r.top]);
  }
  function handles() {
    for (let i = 0; i < 4; i++) {
      const j = (i + 1) % 4;
      const node = button(edges, "", null, "edge");
      node.onpointerdown = (e) => {
        node.setPointerCapture(e.pointerId);
        drag = areas[selected][1][j] - local(e)[j % 2];
      };
      node.onpointermove = (e) => {
        if (node.hasPointerCapture(e.pointerId)) move(j, local(e)[j % 2] + drag);
      };
      node.onkeydown = (e) => {
        if (!e.key.startsWith("Arrow")) return;
        e.preventDefault();
        move(j, areas[selected][1][j] + (["ArrowUp", "ArrowLeft"].includes(e.key) ? -0.05 : 0.05));
      };
    }
    if (mode === "draw") {
      scene.onpointerdown = (e) => {
        scene.setPointerCapture(e.pointerId);
        drag = local(e);
      };
      scene.onpointermove = (e) => {
        if (!scene.hasPointerCapture(e.pointerId)) return;
        const p = local(e);
        for (const j of [0, 1]) {
          move(j, Math.min(drag[j], p[j]));
          move(j + 2, Math.max(drag[j], p[j]));
        }
      };
    }
  }
  function plan() {
    const three = mode === "volume";
    if (["outline", "volume", "remaining"].includes(mode)) {
      const switches = element(main, "div", "views guide");
      for (const [id, title] of [
        ["outline", "Map"],
        ["volume", "3D"],
      ]) {
        const node = button(switches, title, () => show(id), "");
        node.setAttribute("aria-pressed", (id === "volume") === three);
      }
    }
    if (mode === "walk") {
      button(foot, "Finish", next, "primary");
      return;
    }
    if (mode === "draw") {
      handles();
      button(foot, "Review", () => show("outline"), "primary");
      return;
    }
    if (mode === "confirmed") {
      const row = element(foot, "div", "numbers");
      element(
        row,
        "span",
        "",
        areas.filter((a) => !avoid(a)).length === 1 ? "1 area" : areas.length - 1 + " areas",
      );
      element(row, "span", "", limit + " m max");
      element(row, "span", "", batteries() === 1 ? "1 battery" : batteries() + " batteries");
      const actions = element(foot, "div", "pair-actions");
      button(actions, "Edit", edit);
      button(
        actions,
        again ? "Continue" : "Pair drone",
        () => (checked() ? show("searching") : edit()),
        "primary",
      );
      return;
    }
    handles();
    if (mode === "wires") {
      button(
        foot,
        "Wires checked",
        () => {
          wireCheck = true;
          selected = 0;
          show("outline");
        },
        "primary",
      );
      return;
    }
    const tabs = element(foot, "div", "areas");
    areas.forEach((area, i) => {
      const text = area[0];
      const node = button(
        tabs,
        text,
        () => {
          selected = i;
          for (const item of tabs.children) item.setAttribute("aria-pressed", item === node);
          updateMap();
        },
        avoid(area) ? "avoid" : "",
      );
      node.dataset.index = avoid(area) ? "×" : String(i + 1);
      node.setAttribute("aria-pressed", i === selected);
      label(node, (avoid(area) ? "Avoid " : "Scan ") + area[0]);
    });
    const row = element(foot, "div", "numbers");
    const less = label(
      button(row, "−", () => resize(-1), ""),
      "Lower height limit",
    );
    const display = element(row, "span", "", limit + " m max");
    const more = label(
      button(row, "+", () => resize(1), ""),
      "Raise height limit",
    );
    label(
      element(row, "span", "error", "±" + site.error + " m"),
      "Outline error plus or minus " + site.error + " metres",
    );
    element(row, "span", "packs", batteries() === 1 ? "1 battery" : batteries() + " batteries");
    function resize(dir) {
      limit = Number(
        Math.max(0.5, Math.min(site.limit, limit + dir * (kind === "room" ? 0.1 : 1))).toFixed(1),
      );
      less.disabled = limit <= 0.5;
      more.disabled = limit >= site.limit;
      display.textContent = limit + " m max";
      announce(display.textContent);
      edit();
      updateMap();
    }
    less.disabled = limit <= 0.5;
    more.disabled = limit >= site.limit;
    button(
      foot,
      kind === "property" && !wireCheck ? "Check wires" : "Confirm",
      () => (kind === "property" && !wireCheck ? openWires() : confirm()),
      "primary",
    );
  }
  function openWires() {
    selected = areas.findIndex(avoid);
    show("wires");
  }
  function landing() {
    if (!again && areas[0][0] === "Grounds") {
      areas.splice(
        0,
        1,
        ["South", [-2.47, -0.4, 2.47, 1.58]],
        ["North", [-2.47, -2.31, 2.47, -0.4]],
      );
    }
    const firstMissing = interrupted ? 0 : 1;
    if (!again || interrupted) {
      element(foot, "div", "result", "Missing");
      element(
        foot,
        "div",
        "missing",
        areas
          .filter((a) => !avoid(a))
          .slice(firstMissing)
          .map((a) => a[0])
          .join(" · ") || "None",
      );
    }
    if (answer === "unanswered" && !again) {
      const add = button(
        foot,
        "",
        () => {
          accept();
          repaint();
        },
        "panel add",
      );
      const copy = element(add, "span", "", "Unanswered");
      element(copy, "span", "", site.extra);
      element(add, "b", "", "+").setAttribute("aria-hidden", "true");
      label(add, "Add unanswered area, " + site.extra);
    }
    if ((!again || interrupted) && areas.filter((a) => !avoid(a)).length > firstMissing)
      button(
        foot,
        "Next battery",
        () => {
          areas = areas.slice(firstMissing);
          selected = 0;
          again = true;
          wireCheck = false;
          edit();
          show("remaining");
        },
        "primary",
      );
    button(
      foot,
      "Copy files",
      () => show("copy"),
      foot.querySelector(".primary") ? "panel secondary" : "primary",
    );
  }
  function accept() {
    if (!areas.some((a) => a[0] === site.extra))
      areas.splice(areas.length - 1, 0, [site.extra, site.found.slice()]);
    answer = "yes";
  }
  function reply(id) {
    if (!question) return;
    if (id === "yes") accept();
    else answer = id;
    if (id === "mute") muted = true;
    question.remove();
    question = null;
    finishedAt = performance.now();
    delete main.dataset.ask;
    const message =
      id === "yes" ? site.extra + " added" : id === "mute" ? "Questions off" : "Skipped";
    if (id !== "unanswered") {
      const receipt = element(main, "div", "receipt glass guide", message);
      if (!params.has("still")) setTimeout(() => receipt.remove(), 1700);
      announce(message);
    }
  }
  function ask() {
    if (question || muted || asked || again) return;
    const [l, t, r, b] = site.found;
    const margin = site.error / site.unit;
    if (
      areas.some(
        ([name, [x, y, u, v]]) =>
          name === "Grounds" ||
          (x - margin < r && u + margin > l && y - margin < b && v + margin > t),
      )
    )
      return;
    asked = true;
    askedAt = performance.now();
    finishedAt = 0;
    main.dataset.ask = "true";
    // Let the footer reserve the gap above telemetry, even as text grows.
    question = element(foot, "article", "question guide");
    foot.prepend(question);
    label(question, "Scan this area too? " + site.extra + ", " + site.cost + " percent battery");
    question.setAttribute("aria-keyshortcuts", "y n");
    const row = element(question, "div", "ask-title");
    element(row, "strong", "", "Scan this area too?");
    element(row, "span", "listen").innerHTML = wave;
    label(row.lastChild, "Listening for yes or no").setAttribute("role", "img");
    const visuals = element(question, "div", "visuals");
    const canvas = (name) => {
      const el = label(element(visuals, "canvas", ""), name);
      el.width = 320;
      el.height = 152;
      el.setAttribute("role", "img");
      return el;
    };
    const map = canvas(site.extra + " highlighted on map");
    const k = (main.clientHeight < 730 ? 52 : 72) / (2 * site.depth);
    projectView(map, 80, 38, k, 0, Math.PI / 2);
    const ctx = map.getContext("2d");
    ctx.scale(2, 2);
    ctx.fillStyle = "#090b0b86";
    ctx.fillRect(0, 0, 160, 76);
    const area = new Path2D(path(site.found));
    ctx.fillStyle = "#fff6";
    ctx.fill(area);
    ctx.strokeStyle = ink;
    ctx.lineWidth = 2;
    ctx.stroke(area);
    photo(
      canvas(site.extra + " view"),
      [80, 38],
      kind === "room" ? 65 : kind === "property" ? 68 : 75,
      site.picture,
      kind === "property" ? 0.18 : 0.46,
      kind === "property" ? 0.27 : 0.42,
    );
    const info = element(question, "div", "cost");
    element(info, "span", "", site.extra);
    element(info, "span", "", site.cost + "% battery");
    const actions = element(question, "div", "pair-actions");
    button(actions, "Not now", () => reply("no"));
    button(actions, "Scan it too", () => reply("yes"));
    button(question, "Don’t ask", () => reply("mute"), "mute");
    announce(
      "Scan this area too? " +
        site.extra +
        ", " +
        site.cost +
        " percent battery. Listening for yes or no.",
    );
  }
  const orbit = scene.onpointerdown,
    pan = scene.onpointermove;
  function mount(id) {
    if (question) reply("unanswered");
    main.querySelectorAll(".guide").forEach((n) => n.remove());
    mode = id;
    layout = null;
    askedAt = finishedAt = 0;
    clearTimeout(deadline);
    if (id === "thinking" && !params.has("still"))
      deadline = setTimeout(() => show("unclear"), 8000);
    scene.onpointerdown = orbit;
    scene.onpointermove = pan;
    if (id === "mission") active = true;
    if (id === "spin" && active) {
      active = again = false;
      site = cloud = undefined;
      label(scene, "Three dimensional scan");
      delete main.dataset.guide;
    }
    if (!active) return;
    main.dataset.guide = id;
    if (id === "mission") {
      words = "";
      reset(kind);
      announce("");
    }
    if (id === "listening") words = site.example;

    label(
      scene,
      kind === "property"
        ? "Sloping property, house, two barns and overhead wires"
        : kind === "factory"
          ? "Factory floor, shelves, crane and presses"
          : "Living room, sofa, tables and window",
    );
    if (id === "launch") {
      asked = muted = interrupted = false;
    }
    if (["lost", "stop", "reconnect"].includes(id)) interrupted = true;
    if (["searching", "confirm", "joining", "missing", "place", "ready"].includes(id))
      $("#back").onclick = () => show("confirmed");
    if (!stages[id]) return;
    $("#back").onclick = () => {
      if (id === "mission") return show("spin");
      if (id === "confirmed") return edit();
      if (id === "wires") return show("outline");
      show("mission");
    };
    if (["mission", "listening", "thinking"].includes(id)) entry();
    else if (id === "unclear") {
      button(foot, "Draw edge", () => manual("draw"), "primary");
      button(foot, "Walk edge", () => manual("walk"));
    } else if (id === "landed") landing();
    else plan();
  }
  function paint(phase, t) {
    if (!active) return false;
    if (mode === "explore") {
      if (t >= 0.16 && t < 0.79) ask();
      if (t >= 0.79 && question) reply("unanswered");
    }
    if (!stages[mode]) return false;
    if (["mission", "listening", "thinking", "unclear", "landed"].includes(mode)) {
      const w = main.clientWidth,
        h = main.clientHeight;
      // Fit the whole rotating property between the side insets.
      const k = Math.min(w * 0.132, h * (mode === "landed" ? 0.068 : 0.088));
      if (mode === "landed") scene.style.setProperty("--fade", foot.offsetTop + "px");
      photo(
        scene,
        [w * 0.5, h * (mode === "landed" ? 0.385 : 0.5)],
        k,
        [0, kind === "room" ? 1 : 0.24, 0],
        0.55 + 0.1 * Math.sin(phase * 0.35),
        0.68,
      );
      overlay.innerHTML = "";
    } else {
      walked = t;
      renderMap();
    }
    return true;
  }
  function advance() {
    if (!active) return false;
    if (mode === "thinking") show(match() ? "outline" : "unclear");
    else if (mode === "joining" && !params.has("miss")) show(checked() ? "ready" : "outline");
    else if (mode === "land") show("landed");
    else if (mode === "done") show("mission");
    else if (mode === "explore" && again) show("home");
    else return false;
    return true;
  }
  function preview(id) {
    active = true;
    reset(kind);
    words = site.example;
    if (["draw", "walk"].includes(id)) return manual(id);
    if (["question", "offline", "accepted", "declined", "silent"].includes(id)) {
      show("explore");
      if (id === "accepted") reply("yes");
      if (id === "declined") reply("no");
      if (id === "silent") reply("mute");
      return;
    }
    if (id === "unanswered") {
      answer = "unanswered";
      return show("landed");
    }
    if (id === "second") {
      accept();
      again = true;
      areas.shift();
      return show("remaining");
    }
    if (id === "complete") {
      again = true;
      return show("landed");
    }
    if (id === "typed") {
      show("mission");
      const field = $("#instruction");
      field.value = site.example;
      field.oninput();
      return;
    }
    if (id === "grounds") {
      areas = [["Grounds", [-2.47, -2.31, 2.47, 1.58]], areas[2]];
      return show("outline");
    }
    if (id === "remaining") {
      again = true;
      areas.shift();
    }
    if (id === "explore") asked = true;
    if (id === "wires") selected = 2;
    if (id === "confirmed") {
      wireCheck = true;
      locked = snapshot();
    }
    show(id);
  }
  document.addEventListener("keydown", (e) => {
    if (question && ["y", "n"].includes(e.key.toLowerCase()))
      reply(e.key.toLowerCase() === "y" ? "yes" : "no");
  });
  function spoken(text) {
    if (mode === "listening") {
      words = text.trim();
      next();
    } else if (question && /^(yes|no)$/i.test(text.trim())) reply(text.trim().toLowerCase());
  }
  function focus() {
    if (!askedAt || params.has("still") || main.hasAttribute("data-reduced"))
      return question ? 1 : 0;
    const now = performance.now();
    const step = (ms) => {
      const t = Math.min(1, Math.max(0, ms / 440));
      return t * t * (3 - 2 * t);
    };
    return step(now - askedAt) * (finishedAt ? 1 - step(now - finishedAt) : 1);
  }
  return {
    stages,
    mount,
    paint,
    advance,
    preview,
    spoken,
    ground,
    focus,
    get home() {
      return site?.home;
    },
    get limit() {
      return limit;
    },
    get active() {
      return active;
    },
    get cloud() {
      return cloud;
    },
    get kind() {
      return kind;
    },
    get again() {
      return again;
    },
    get unit() {
      return site?.unit ?? 1;
    },
    get answer() {
      return answer;
    },
    checked,
    snapshot,
  };
}
globalThis.missionGuide = missionGuide;
