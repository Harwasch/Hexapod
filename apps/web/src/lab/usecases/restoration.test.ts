import { describe, expect, it } from "vitest";
import { ceiling, FINISH, LEAD } from "../engine/pacer";
import { plans } from "../engine/plans";
import { pulledBy } from "../world/plan";
import { SWATH_ACRES } from "../world/terrain";
import { restoration } from "./restoration";

describe("restoration scenario", () => {
  it("ships the still's counters at the simulated pass's real end values", () => {
    const plan = plans[restoration.plan]();
    const final = Object.fromEntries(restoration.counters.map((c) => [c.key, c.final]));
    expect(final.removed).toBe(String(pulledBy(plan, plan.duration)));
    expect(final.acres).toBe(SWATH_ACRES.toFixed(1));
  });

  it("orders its chapters and rests inside the story", () => {
    const { hold, descend, chase, pull } = restoration.beats;
    expect(0 < hold && hold < descend && descend < chase && chase < pull && pull < 1).toBe(true);
    const rests = [...restoration.rests];
    expect(rests).toEqual([...rests].sort((a, b) => a - b));
    expect(rests[0]).toBe(0);
    expect(rests.at(-1)).toBe(1);
    expect(rests).toContain(descend);
    expect(rests).toContain(pull);
  });

  it("paces the story calmly: 20-25 s in all, no chapter under a second", () => {
    expect(restoration.duration).toBeGreaterThanOrEqual(20);
    expect(restoration.duration).toBeLessThanOrEqual(25);
    const { hold, descend, chase, pull } = restoration.beats;
    const chapters = [hold, descend - hold, chase - descend, pull - chase, 1 - pull];
    for (const share of chapters) expect(share * restoration.duration).toBeGreaterThan(1);
  });

  it("ends the story at the end of its pinned runway, with no dead scroll after it", () => {
    // Runway in screens (svh / 100); the pinned frame is one screen tall.
    for (const length of [restoration.story.wide, restoration.story.tall]) {
      const match = /^(\d+(?:\.\d+)?)svh$/.exec(length);
      expect(match).not.toBeNull();
      const range = Number(match?.[1]) / 100 - 1;
      // Long enough to finish a normal scroll's story while pinned: at the top speed of 1/8 per
      // second the story takes 8 s, and the page puts its end FINISH screens before the pin's.
      expect(range).toBeGreaterThanOrEqual(5);
      expect(range).toBeLessThanOrEqual(7);
      expect(range).toBeGreaterThan(FINISH + 3);
      // The final frame becomes reachable half a screen before the pinned section ends, so the
      // price block follows within half a screen of the last frame...
      const finalAt = range - LEAD;
      expect(ceiling(finalAt, range, 1)).toBeCloseTo(1, 9);
      expect(range - finalAt).toBeLessThanOrEqual(1);
      // ...and not before: earlier on, the story is held below its end.
      expect(ceiling(finalAt - 0.05, range, 1)).toBeLessThan(1);
    }
  });

  it("has one short headline", () => {
    expect(restoration.headline).toBe("Rangehand works outdoors.");
    expect(restoration.headline.split(" ").length).toBeLessThanOrEqual(6);
  });
});
