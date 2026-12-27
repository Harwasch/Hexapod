import { describe, expect, it } from "vitest";

import { STILL_MS, Stillness } from "./still";

const G = [0, 9.8, 0];

describe("Stillness", () => {
  it("calls a desk camera with no motion sensor fixed after a moment", () => {
    const s = new Stillness(0, true);
    expect(s.fixed(1000)).toBe(false);
    expect(s.fixed(3000)).toBe(true);
    expect(new Stillness(0, false).fixed(60_000)).toBe(false);
  });

  it("needs ten still seconds and drops at the first turn", () => {
    const s = new Stillness(0, false);
    for (let ms = 0; ms <= STILL_MS; ms += 100) s.observe(ms, G, [0.5, 0, 0]);
    expect(s.fixed(STILL_MS)).toBe(true);
    s.observe(STILL_MS + 100, G, [20, 0, 0]);
    expect(s.fixed(STILL_MS + 100)).toBe(false);
    s.observe(STILL_MS + 200, G, [0, 0, 0]);
    expect(s.fixed(STILL_MS + 5000)).toBe(false);
    expect(s.fixed(2 * STILL_MS + 200)).toBe(true);
  });

  it("drops when it is picked up without turning", () => {
    const s = new Stillness(0, false);
    s.observe(0, G, null);
    s.observe(STILL_MS, G, null);
    expect(s.fixed(STILL_MS)).toBe(true);
    s.observe(STILL_MS + 100, [0, 11, 0], null);
    expect(s.fixed(STILL_MS + 100)).toBe(false);
  });
});
