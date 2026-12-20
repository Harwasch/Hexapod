import { expect, test } from "vitest";
import vectors from "../fixtures/observe.json";

test("Build and worker refinement vectors", () => {
  expect(JSON.stringify({ keepImproving: true, quality: "high" })).toBe(vectors.build);
  expect(JSON.stringify({ reason: "coverage", tileId: "floor-7", version: 42 })).toBe(
    vectors.refine,
  );
});
