import { afterEach, describe, expect, it } from "vitest";
import { heightAt, normalAt, proceduralHeight, setHeightSource } from "./terrain";

afterEach(() => setHeightSource(null));

describe("terrain height source", () => {
  it("is the procedural hill unless a source is set", () => {
    for (const [x, z] of [
      [0, 0],
      [-40, 30],
      [300, -500],
    ] as const)
      expect(heightAt(x, z)).toBe(proceduralHeight(x, z));
  });
  it("reads a swapped-in source everywhere heights are asked for, and restores on null", () => {
    setHeightSource((x, z) => 0.1 * x - 0.2 * z);
    expect(heightAt(10, 5)).toBeCloseTo(0, 12);
    // normalAt follows: a plane rising 0.1 per metre along +x and 0.2 along -z.
    const n = normalAt(0, 0).clone();
    expect(n.x / n.y).toBeCloseTo(-0.1, 9);
    expect(n.z / n.y).toBeCloseTo(0.2, 9);
    setHeightSource(null);
    expect(heightAt(10, 5)).toBe(proceduralHeight(10, 5));
  });
});
