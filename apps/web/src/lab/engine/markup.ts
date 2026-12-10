import type { Scenario } from "./scenario";

/**
 * The story stage's markup, rendered at build time: poster (the first paint and the LCP),
 * the canvas the 3D fades in on, the one headline, the counters, the Simulated label and the
 * pause control. The counters ship at their final values for the still (reduced motion, no
 * WebGL); the engine resets them when it starts.
 */
const escape = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");

const pause = `<button class="lab-pause" type="button" data-pause data-state="playing" hidden aria-label="Pause animation"><svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path class="i-pause" d="M7 5v10M13 5v10"/><path class="i-play" d="M7 4.5v11l9 -5.5z"/></svg></button>`;

export function storyPoster(s: Scenario): string {
  return `<picture class="lab-poster"><source media="(min-aspect-ratio: 1/1)" srcset="/lab/${s.poster}-wide.webp" width="1600" height="1000"><img src="/lab/${s.poster}-tall.webp" alt="" width="780" height="1688" fetchpriority="high" decoding="async"></picture>`;
}

export function storyStage(s: Scenario): string {
  const counters = s.counters
    .map(
      (c) =>
        `<p><output data-counter="${c.key}">${escape(c.final)}</output><span>${escape(c.label)}</span></p>`,
    )
    .join("");
  return `<section class="lab-stage story" data-lab-stage aria-label="${escape(s.label)}" style="--story-wide:${s.story.wide};--story-tall:${s.story.tall}">
      <div class="lab-pin">${storyPoster(s)}<canvas class="lab-gl" aria-hidden="true"></canvas><h1 class="lab-h1">${escape(s.headline)}</h1>
        <div class="lab-stats">${counters}</div>
        <div class="lab-tools"><span class="lab-sim">Simulated</span>${pause}</div>
      </div>
    </section>`;
}

/** Head tags: the poster preloads for the first paint, one per orientation. */
export function storyHead(s: Scenario): string {
  return `<link rel="preload" as="image" href="/lab/${s.poster}-tall.webp" media="(max-aspect-ratio: 1/1)" fetchpriority="high"><link rel="preload" as="image" href="/lab/${s.poster}-wide.webp" media="(min-aspect-ratio: 1/1)" fetchpriority="high">`;
}
