import { describe, expect, it } from "vitest";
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

  it("has one short headline", () => {
    expect(restoration.headline).toBe("Invasive plants, pulled by robot.");
    expect(restoration.headline.split(" ").length).toBeLessThanOrEqual(6);
  });
});
