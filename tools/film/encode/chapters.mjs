/**
 * The film's chapters, in order, as the contract (tools/film/README.md) names them. The frame
 * counts are a guess for placeholder frames until timeline/out/timeline.json lands; once it
 * exists, its `chapters` win everywhere (encode.mjs, film-data.mjs).
 *
 * Holds are one rendered frame that the player shows for the chapter's hold seconds.
 */
export const FPS = 24;

export const GUESS = [
  { id: "opening", frames: 1, hold: true },
  { id: "descent", frames: 108, hold: false },
  { id: "chase", frames: 216, hold: false },
  { id: "overview", frames: 216, hold: false },
  { id: "map", frames: 1, hold: true },
  { id: "end", frames: 12, hold: false },
];

export const CROPS = {
  wide: { width: 1920, height: 1080 },
  tall: { width: 1080, height: 1920 },
};

/** Adds global `start` frames to a chapter list. */
export function withStarts(chapters) {
  let start = 0;
  return chapters.map((c) => {
    const out = { id: c.id ?? c.name, start, frames: c.frames, hold: Boolean(c.hold) };
    // A hold's authored seconds, and a held frame that is another chapter's (map = overview's last).
    if (c.seconds !== undefined) out.seconds = c.seconds;
    if (c.source !== undefined) out.source = c.source;
    start += c.frames;
    return out;
  });
}
