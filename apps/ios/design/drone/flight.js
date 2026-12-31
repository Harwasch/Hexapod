// Metres, Y up. Rotor decks are horizontal sections through the aircraft.
// Project every section with the room camera, including the motor shafts and shell.
const tau = Math.PI * 2;
const ease = (t) => t * t * (3 - 2 * t);
const mix = (a, b, t) => a + (b - a) * t;
function aircraft({
  project,
  pose,
  yaw,
  tilt,
  scale,
  phase,
  state,
  home,
  boxOffset,
  ground = 0,
  homeY = 0,
}) {
  const { x, y, z, bearing } = pose;
  const [px, py] = project(x, y, z),
    [fx, fy] = project(x, ground, z);
  const ink = "#f5f4f0",
    warm = "#ffcf87",
    dark = "#101515";
  const quiet = ["reconnect", "unknown"].includes(state);
  const descent = ["land", "blocked"].includes(state);
  const returning = ["low", "home"].includes(state);
  const spin = state !== "ready" && !quiet;
  const deck = Math.sin(tilt);
  const ring = (radius, opacity = 1, attr = "", color = ink) =>
    `<ellipse cx="${fx}" cy="${fy}" rx="${radius}" ry="${radius * deck}" fill="none" stroke="${color}" opacity="${opacity}" stroke-width="1.8" ${attr}/>`;
  const line = (points, attr) =>
    `<polyline points="${points.join(" ")}" fill="none" stroke="${ink}" stroke-linecap="round" ${attr}/>`;
  let art = `<defs>
    <linearGradient id="porcelain" x2=".3" y2="1"><stop stop-color="#fefff8"/><stop offset=".65" stop-color="#cdd2ce"/><stop offset="1" stop-color="#868d89"/></linearGradient>
    <radialGradient id="shade"><stop stop-color="#090907" stop-opacity=".72"/><stop offset="1" stop-color="#090907" stop-opacity="0"/></radialGradient>
    </defs>`;
  if (state === "reconnect") {
    for (let i = 0; i < 3; i++) {
      const wave = (phase * 0.55 + i / 3) % 1;
      art += `<circle cx="${px}" cy="${py}" r="${52 + wave * 85}" stroke="${ink}" fill="none" opacity="${0.5 * (1 - wave)}"/>`;
    }
  }
  if (state === "lost") {
    const extent = scale * 0.31 + Math.sin(phase * 4) * 4;
    for (const side of [-1, 1])
      for (const edge of [-1, 1])
        art += `<path transform="translate(${px + extent * side} ${py + extent * edge * 0.65}) scale(${side} ${edge})" d="M-13 0H0V-13" stroke="${warm}" stroke-linecap="round" stroke-width="2" fill="none"/>`;
  }
  if (!quiet) {
    const r = scale * (0.23 + 0.08 * y);
    art += `<ellipse cx="${fx}" cy="${fy}" rx="${r}" ry="${r * deck}" fill="url(#shade)"/>`;
    if (["turn", "lock", "explore"].includes(state)) art += ring(scale * 0.12, 0.6);
    if (descent || state === "ready" || state === "launch") {
      art +=
        ring(scale * 0.3, 0.45) +
        ring(scale * 0.235, 1, 'stroke-dasharray="14 4"', state === "blocked" ? warm : ink);
    }
    if (returning) {
      const end = project(home[0], homeY, home[1]);
      art +=
        line(
          [[fx, fy], end],
          `stroke-width="3" stroke-dasharray="3 9" stroke-dashoffset="${phase * 24}"`,
        ) +
        `<g transform="translate(${end}) scale(1 ${deck})"><circle r="29" fill="#10151577" stroke="${ink}" stroke-width="2"/><path d="M-8 -10v20M8 -10v20M-8 0H8" stroke="${ink}" stroke-width="3"/></g>`;
    }
    if (state !== "ready")
      art += line(
        [
          [px, py],
          [fx, fy],
        ],
        'stroke-dasharray="2 5" stroke-width="1.5" opacity=".78"',
      );
    if (state === "blocked")
      art += `<g transform="translate(${fx + boxOffset} ${fy})"><path d="M-26 -25l19 -12 34 11 -18 14Z" fill="#e3ba87"/><path d="M-26 -25l35 13v24l-35 -13Z" fill="#b47750"/><path d="M9 -12l18 -14v24L9 12Z" fill="#895336"/><path d="M-43 -8l-10 7 10 7M43 -8l10 7 -10 7" stroke="${warm}" stroke-width="3" fill="none"/></g>`;
    if (descent && state === "land")
      for (let i = 0; i < 2; i++)
        art += `<path transform="translate(${px} ${py + (fy - py) * 0.64 + i * 9})" d="M-9 -4L0 2 9 -4" stroke="${ink}" stroke-width="2.5" fill="none"/>`;
  }
  if (["turn", "lock", "explore"].includes(state)) {
    // A 3:2 frustum, pitched down with the inset camera.
    const ray = (l, d, h) =>
      project(
        x + l * Math.cos(bearing) - d * Math.sin(bearing),
        y + h,
        z - l * Math.sin(bearing) - d * Math.cos(bearing),
      );
    const lens = ray(0, 0.16, 0);
    const corners = [
      [-1, -1],
      [1, -1],
      [1, 1],
      [-1, 1],
    ].map(([a, b]) =>
      ray(
        0.8 * a * 0.62,
        0.16 + 0.62 * (Math.cos(0.26) + b * 0.533 * Math.sin(0.26)),
        0.62 * (-0.257 + b * 0.533 * Math.cos(0.26)),
      ),
    );
    corners.forEach((p, i) => {
      const q = corners[(i + 1) % 4];
      art +=
        `<polygon points="${lens} ${p} ${q}" fill="#fffce6" fill-opacity="${i === 2 ? 0.19 : 0.09}"/>` +
        line([lens, p, q], 'opacity=".55"');
    });
  }
  if (state === "stop") {
    const radius = scale * (0.32 + 0.045 * Math.cos(phase * 4));
    art += ring(radius, 0.9) + ring(radius + scale * 0.09, 0.5);
  }
  // Local X/Z basis and vertical displacement for each height slice.
  const a = bearing - yaw,
    c = Math.cos(a),
    s = Math.sin(a),
    k = (scale * 0.39) / 260;
  const plane = (h) =>
    `<g transform="matrix(${k * c} ${-k * s * deck} ${k * s} ${k * c * deck} ${px} ${py - h * k * Math.cos(tilt)})">`;
  const fans = [
    [-66, -66],
    [66, -66],
    [-66, 66],
    [66, 66],
  ];
  art += `<g class="airframe" opacity="${quiet ? 0.54 : 1}">`;
  for (const h of [-15, -7, 0]) {
    art += plane(h);
    fans.forEach(([u, v], i) => {
      art += `<g transform="translate(${u} ${v})"><circle r="62" stroke="${h === 0 ? "url(#porcelain)" : dark}" stroke-width="8" fill="${h === -15 ? "#101515ad" : "none"}"/>`;
      if (h === 0)
        art += `<path d="M-45 -39L45 39M-45 39L45 -39" stroke="#4c5351" stroke-width="5"/>
      <circle r="51" fill="#e9f1ec" opacity="${spin ? 0.31 : 0}"/>
      <path transform="rotate(${i * 62 + (spin ? phase * 710 * (u * v > 0 ? -1 : 1) : 0)})" d="M0 6Q-48 9 -55 -9L-43 -16 0 -5Q44 -9 55 9L43 16Z" fill="url(#porcelain)"/>
      <circle r="10" fill="${ink}" stroke="#555c58" stroke-width="3"/>`;
      art += "</g>";
    });
    art += "</g>";
  }
  for (let h = -26; h <= 22; h += 6)
    art +=
      plane(h) +
      `<rect x="-39" y="-123" width="78" height="235" rx="26" fill="${h > 8 ? "#848b85" : "#252a29"}"/></g>`;
  art +=
    plane(26) +
    `<rect x="-39" y="-106" width="78" height="222" rx="26" fill="url(#porcelain)" stroke="#fffff7" stroke-width="3"/>
  <rect x="-28" y="-35" width="56" height="132" rx="15" stroke="#808580" fill="url(#porcelain)" stroke-width="3"/>
  <path d="M-20 -72h40M-20 -64h40M-20 -56h40" stroke="#686962" stroke-width="4"/>
  <circle cy="60" r="11" fill="#4f5450"/><path d="M-14 38h28" stroke="${state === "low" ? warm : ink}" stroke-width="6" stroke-dasharray="5 3"/></g></g>`;
  return art;
}
globalThis.aircraft = aircraft;
function rehearsal(state, t, home, previous) {
  const ground = { x: home[0], y: 0.06, z: home[1], bearing: 0.95 };
  const hover = { ...ground, y: 1.32 };
  const traverse = (p) => ({
    ...hover,
    x: home[0] + 0.36 * Math.sin(Math.PI * p),
    z: mix(home[1], -0.56, ease(p)),
    bearing: 0.95 + 0.57 * ease(p),
  });
  const from = previous || traverse(state === "low" || state === "home" ? 1 : 0.55);
  switch (state) {
    case "ready":
      return ground;
    case "launch":
      return { ...ground, y: mix(0.06, 1.32, ease(t)) };
    case "turn":
      return { ...hover, bearing: 0.95 + tau * ease(t) };
    case "lock":
      return hover;
    case "explore":
      return traverse(t);
    case "low":
    case "home":
      return { ...from, x: mix(from.x, home[0], ease(t)), z: mix(from.z, home[1], ease(t)) };
    case "land":
      return { ...(previous || hover), y: mix(previous?.y ?? 1.32, 0.06, ease(t)) };
    case "blocked":
      return { ...hover, y: 0.85 };
    default:
      return from;
  }
}
globalThis.rehearsal = rehearsal;
