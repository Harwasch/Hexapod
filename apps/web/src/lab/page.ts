import { brand, brandStyles } from "../brand";
import { escape, mark, pricing } from "../offers/page";
import { hillsideHero } from "./hillside/markup";
import { robotEyeHero } from "./robotEye/markup";

/**
 * The two 3D lab prototypes share one shell: a header, a pinned full-screen stage (poster
 * image first, the WebGL canvas fades in over it), and the restoration price block with the
 * Reserve button. Each page owns only its stage overlay (markup.ts) and its scene.
 */
export type LabPage = "hillside" | "robot-eye";

export interface LabHero {
  /** Pinned-stage scroll length, e.g. "520svh"; "100svh" for no scroll story. */
  story: string;
  /** Accessible name of the stage. */
  label: string;
  /** Overlay markup: the one headline, labels, numbers, controls. */
  overlay: string;
}

const heroes: Record<LabPage, LabHero> = { hillside: hillsideHero, "robot-eye": robotEyeHero };

const pause = `<button class="lab-pause" type="button" data-pause data-state="playing" hidden aria-label="Pause animation"><svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path class="i-pause" d="M7 5v10M13 5v10"/><path class="i-play" d="M7 4.5v11l9 -5.5z"/></svg></button>`;

export function poster(page: LabPage): string {
  return `<picture class="lab-poster"><source media="(min-aspect-ratio: 1/1)" srcset="/lab/${page}-wide.webp" width="1600" height="1000"><img src="/lab/${page}-tall.webp" alt="" width="780" height="1688" fetchpriority="high" decoding="async"></picture>`;
}

export function renderLab(page: LabPage): string {
  const hero = heroes[page];
  return `<header class="lab-bar"><a class="wordmark" href="/offers" translate="no">${mark}<span>${escape(brand.wordmark)}</span></a><a class="lab-bar-cta" href="/offers/restoration#reserve" data-reserve>Reserve</a></header>
  <main id="main" class="lab lab-${page}">
    <section class="lab-stage" data-lab-stage aria-label="${escape(hero.label)}" style="--story:${hero.story}">
      <div class="lab-pin">${poster(page)}<canvas class="lab-gl" aria-hidden="true"></canvas>${hero.overlay}
        <div class="lab-tools"><span class="lab-sim">Simulated</span>${pause}</div>
      </div>
    </section>
    <div class="lab-after">${pricing("restoration")}<a class="lab-reserve" href="/offers/restoration#reserve" data-reserve>Reserve a 2027 slot</a></div>
  </main>`;
}

const head = (page: LabPage) =>
  `<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="preload" as="image" href="/lab/${page}-tall.webp" media="(max-aspect-ratio: 1/1)" fetchpriority="high"><link rel="preload" as="image" href="/lab/${page}-wide.webp" media="(min-aspect-ratio: 1/1)" fetchpriority="high"><link rel="preload" href="/fonts/bricolage-grotesque-latin.woff2" as="font" type="font/woff2" crossorigin><meta name="theme-color" content="#2a2217"><style>:root{${brandStyles}}</style>`;

export function labDocument(html: string): string {
  const match = /data-lab-page="(hillside|robot-eye)"/.exec(html);
  if (!match) return html;
  const page = match[1] as LabPage;
  return html
    .replace("<!-- lab-content -->", renderLab(page))
    .replace("<!-- lab-head -->", head(page))
    .replace(
      "<title>Lab</title>",
      `<title>${escape(brand.name)} · ${page === "hillside" ? "Hillside" : "Robot’s eye"}</title>`,
    );
}
