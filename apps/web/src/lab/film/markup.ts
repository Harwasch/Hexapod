/**
 * The film stage's markup, rendered at build time (no browser code): the poster (the first paint
 * and the LCP, the film's opening frame), the canvas the film draws on, the one headline, the
 * counters, the Simulated label and the pause control. The counters ship at their final values
 * for the still (reduced motion); the player sets them per frame once it runs.
 *
 * The section's height is the runway (runway.ts): every chapter's screens but the tail, plus the
 * screen over which the stage scrolls away.
 */
import { sectionHeight } from "./runway";

export interface FilmHero {
  /** Names the poster frames: /lab/<poster>-{tall,wide}.webp. */
  poster: string;
  headline: string;
  /** Accessible name of the stage. */
  label: string;
  counters: readonly { key: "removed" | "acres"; label: string; final: string }[];
}

export const hillside: FilmHero = {
  poster: "hillside",
  headline: "Rangehand works outdoors.",
  label: "Simulated pass over a hillside",
  counters: [
    { key: "removed", label: "Pulled", final: "412" },
    { key: "acres", label: "Acres", final: "3.2" },
  ],
};

const escape = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");

const pause = `<button class="lab-pause" type="button" data-pause data-state="playing" hidden aria-label="Pause animation"><svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path class="i-pause" d="M7 5v10M13 5v10"/><path class="i-play" d="M7 4.5v11l9 -5.5z"/></svg></button>`;

export function filmStage(hero: FilmHero): string {
  const counters = hero.counters
    .map(
      (c) =>
        `<p><output data-counter="${c.key}">${escape(c.final)}</output><span>${escape(c.label)}</span></p>`,
    )
    .join("");
  const height = sectionHeight();
  return `<section class="lab-stage story film" data-lab-stage aria-label="${escape(hero.label)}" style="--story-wide:${height};--story-tall:${height}">
      <div class="lab-pin"><picture class="lab-poster"><source media="(min-aspect-ratio: 1/1)" srcset="/lab/${hero.poster}-wide.webp" width="1920" height="1080"><img src="/lab/${hero.poster}-tall.webp" alt="" width="1080" height="1920" fetchpriority="high" decoding="async"></picture><canvas class="lab-gl" aria-hidden="true"></canvas><h1 class="lab-h1">${escape(hero.headline)}</h1>
        <div class="lab-stats">${counters}</div>
        <div class="lab-tools"><span class="lab-sim">Simulated</span>${pause}</div>
      </div>
    </section>`;
}

/** Head tags: the poster preloads for the first paint, one per orientation; the manifest after. */
export function filmHead(hero: FilmHero): string {
  return `<link rel="preload" as="image" href="/lab/${hero.poster}-tall.webp" media="(max-aspect-ratio: 1/1)" fetchpriority="high"><link rel="preload" as="image" href="/lab/${hero.poster}-wide.webp" media="(min-aspect-ratio: 1/1)" fetchpriority="high">`;
}
