import type { OfferSlug } from "./config";

/**
 * Hero scenes: drawn SVG on one shared timeline of SCENE_SECONDS. Every moving part is a CSS
 * animation whose delay places it on that timeline, so main.ts can scrub the whole scene by setting
 * one currentTime on each animation (drag to compare, pause, replay). Rendered at build time; the
 * markup is complete without JavaScript.
 */
export const SCENE_SECONDS = 5;

/** Deterministic scatter: the same seedlings on every build, server and preview. */
function random(seed: number): () => number {
  let state = seed;
  return () => (state = (state * 9301 + 49297) % 233280) / 233280;
}

const round = (value: number) => Math.round(value * 10) / 10;

/** Seconds into the sweep at which the band reaches x (the band crosses -60 → 450 over the run). */
const atX = (x: number) => round(((x + 60) / 510) * SCENE_SECONDS * 0.92);

interface Seedling {
  x: number;
  y: number;
  k: number;
}

function seedlings(): Seedling[] {
  const next = random(7);
  const bands: [number, number, number][] = [
    [128, 22, 0.78],
    [186, 26, 0.92],
    [252, 30, 1.08],
  ];
  return Array.from({ length: 42 }, (_, i) => {
    const [top, spread, k] = bands[i % 3] ?? [186, 26, 1];
    const x = 16 + next() * 358;
    return { x: round(x), y: round(top + next() * spread - (x > 260 ? 8 : 0)), k };
  }).sort((a, b) => a.x - b.x);
}

export const RESTORATION_PLANTS = seedlings().length;

function hillside(): string {
  const plants = seedlings()
    .map(({ x, y, k }) => {
      const t = atX(x);
      return `<g class="plant" style="--d:${t}s"><path class="stem" d="M${x} ${y}v${round(-11 * k)}m0 ${round(5 * k)}q${round(-6 * k)} ${round(-2 * k)} ${round(-7 * k)} ${round(-8 * k)}m${round(7 * k)} ${round(3 * k)}q${round(5 * k)} -1 ${round(6 * k)} ${round(-7 * k)}"/><path class="stake" d="M${x + 1} ${y}v${round(-22 * k)}"/><path class="flag" d="M${x + 1} ${round(y - 22 * k)}l${round(10 * k)} ${round(2.4 * k)}l${round(-10 * k)} ${round(4.6 * k)}z"/></g><circle class="dot" style="--d:${round(t + 0.35)}s" cx="${x}" cy="${round(y - 2)}" r="${round(2.4 * k)}"/>`;
    })
    .join("");
  const grass = random(3);
  const tufts = Array.from({ length: 34 }, () => {
    const x = round(grass() * 390);
    const y = round(96 + grass() * 216);
    return `M${x} ${y}l2.5 -8M${x + 4} ${y}l-1 -7`;
  }).join("");
  return `<svg class="scene-art" viewBox="0 36 390 284" aria-hidden="true" focusable="false">
    <path class="hill hill-far" d="M0 82C80 52 170 74 250 58S360 40 390 50V320H0Z"/>
    <path class="hill hill-mid" d="M0 132C90 104 200 130 290 108S370 96 390 104V320H0Z"/>
    <path class="hill hill-near" d="M0 204C110 180 220 210 320 186S380 178 390 182V320H0Z"/>
    <path class="tufts" d="${tufts}"/>
    <path class="plot" pathLength="1" d="M18 116L360 92L378 292L10 302Z"/>
    <g class="plants">${plants}</g>
    <g class="sweep">
      <rect class="band" x="-26" y="40" width="52" height="280"/>
      <path class="band-edge" d="M0 40V320"/>
      <g class="crew" transform="translate(-4 214)">
        <rect class="carrier" x="-30" y="2" width="34" height="15" rx="3"/>
        <path class="track" d="M-30 21h34"/>
        <circle class="wheel" cx="-24" cy="21" r="4.5"/><circle class="wheel" cx="-2" cy="21" r="4.5"/>
        <path class="mast" d="M-6 2v-9m0 0l5 -4"/>
        <circle class="head" cx="20" cy="-22" r="5.5"/>
        <path class="body" d="M20 -16v20m0 0l-6 15m6 -15l6 15m-6 -26l-10 9"/>
      </g>
    </g>
  </svg>`;
}

function home(): string {
  // Litter in the five-foot band, cleared when the sweep's hand passes its angle.
  const next = random(5);
  const cx = 195;
  const cy = 168;
  const litter = Array.from({ length: 34 }, (_, i) => {
    const turn = (i + next() * 0.6) / 34;
    const angle = turn * Math.PI * 2 - Math.PI / 2;
    const radiusX = 98 + next() * 18;
    const radiusY = 78 + next() * 16;
    const x = round(cx + Math.cos(angle) * radiusX);
    const y = round(cy + Math.sin(angle) * radiusY);
    const t = round(turn * SCENE_SECONDS * 0.86);
    const shape =
      i % 3 === 0
        ? `<path class="leaf" d="M${x - 5} ${y}q5 -8 10 0q-5 7 -10 0z"/>`
        : i % 3 === 1
          ? `<path class="twig" d="M${x - 6} ${y + 2}l12 -4m-6 2l2 -5"/>`
          : `<path class="weed" d="M${x} ${y + 3}v-7m0 3l-4 -4m4 2l4 -4"/>`;
    return `<g class="litter" style="--d:${t}s">${shape}</g>`;
  }).join("");
  const grass = random(9);
  const tufts = Array.from({ length: 40 }, () => {
    const x = round(grass() * 390);
    const y = round(grass() * 320);
    const inside = x > 72 && x < 318 && y > 72 && y < 266;
    return inside ? "" : `M${x} ${y}l2.5 -8M${x + 4} ${y}l-1 -7`;
  }).join("");
  return `<svg class="scene-art" viewBox="0 0 390 320" aria-hidden="true" focusable="false">
    <rect class="ground" width="390" height="320"/>
    <path class="tufts" d="${tufts}"/>
    <g class="shrubs"><circle cx="34" cy="44" r="20"/><circle cx="58" cy="30" r="14"/><circle cx="352" cy="282" r="22"/><circle cx="330" cy="300" r="14"/></g>
    <rect class="ring" x="77" y="78" width="236" height="180" rx="26"/>
    <rect class="ring-edge" x="77" y="78" width="236" height="180" rx="26"/>
    <g class="hand"><path class="hand-line" d="M195 168V58"/><circle class="hand-crew" cx="195" cy="70" r="6"/></g>
    <g class="litters">${litter}</g>
    <g class="house">
      <rect class="roof" x="121" y="112" width="148" height="112" rx="2"/>
      <path class="roof-shade" d="M195 112h74v112h-74z"/>
      <path class="ridge" d="M121 112l38 56h72l38 -56M121 224l38 -56M269 224l-38 -56"/>
      <rect class="chimney" x="146" y="128" width="16" height="16"/>
    </g>
    <g class="dimension"><path d="M77 66h44M77 60v12M121 60v12"/><text x="99" y="56">5 ft</text></g>
    <g class="stamp" transform="translate(206 236) rotate(-4)">
      <rect class="stamp-box" width="148" height="44" rx="6"/>
      <path class="stamp-check" d="M14 22l6 6 11 -13"/>
      <text class="stamp-title" x="42" y="20">Recorded</text>
      <text class="stamp-date" x="42" y="35">Example, May 2027</text>
    </g>
  </svg>`;
}

function controls(slug: OfferSlug): string {
  return `<div class="scene-bar"><span class="scene-label">Simulated ${slug === "restoration" ? "pass" : "visit"}</span><button type="button" class="scene-toggle" data-state="playing" aria-label="Pause animation"><svg viewBox="0 0 20 20" aria-hidden="true"><path class="i-pause" d="M7 5v10M13 5v10"/><path class="i-play" d="M7 4.5v11l9 -5.5z"/><path class="i-replay" d="M5.5 7.5A6 6 0 1 1 4 11M5.5 3.5v4h4"/></svg></button></div>`;
}

/** The page's one authored moment: the job being done, then the record it leaves. */
export function scene(slug: OfferSlug): string {
  // Restoration counts its pulled plants; Zone 0's ring needs no number (the facts carry the 5 ft).
  const count =
    slug === "restoration"
      ? `<p class="scene-count"><output class="count" data-total="${RESTORATION_PLANTS}">${RESTORATION_PLANTS}</output><span>plants pulled and mapped</span></p>`
      : "";
  return `<figure class="scene scene-${slug}" data-scene="${slug}" data-seconds="${SCENE_SECONDS}" aria-label="${slug === "restoration" ? "Illustration: a crew and robot carrier sweep a hillside, pulling flagged seedlings and mapping each one" : "Illustration: dry litter is cleared from the five-foot ring around a home, then the visit is recorded"}">
    <div class="scene-stage">${slug === "restoration" ? hillside() : home()}<span class="scrub-hint" aria-hidden="true"><svg viewBox="0 0 24 12"><path d="M6 1 1 6l5 5M18 1l5 5-5 5M1 6h22"/></svg></span></div>
    ${count}${controls(slug)}
  </figure>`;
}

/** Small still drawings for the offer index; no ids, no motion. */
export function miniScene(slug: OfferSlug): string {
  if (slug === "restoration") {
    const flags = [44, 92, 150, 204, 262]
      .map(
        (x, i) =>
          `<path class="stake" d="M${x} ${78 - (i % 2) * 8}v-24"/><path class="flag" d="M${x} ${54 - (i % 2) * 8}l12 3-12 5z"/>`,
      )
      .join("");
    return `<svg class="mini" viewBox="0 0 300 110" aria-hidden="true" focusable="false"><path class="hill hill-mid" d="M0 52C70 32 160 50 230 38S290 30 300 34V110H0Z"/><path class="hill hill-near" d="M0 84C80 66 170 90 300 70V110H0Z"/>${flags}</svg>`;
  }
  return `<svg class="mini" viewBox="0 0 300 110" aria-hidden="true" focusable="false"><rect class="ring" x="92" y="12" width="116" height="88" rx="14"/><rect class="ring-edge" x="92" y="12" width="116" height="88" rx="14"/><rect class="roof" x="114" y="30" width="72" height="52" rx="2"/><path class="ridge" d="M114 30l18 26h36l18 -26M114 82l18 -26M186 82l-18 -26"/></svg>`;
}
