import { expect, test } from "vitest";
import { scaleBar } from "./scale";
test("the target plane spans twice the orbit distance at 90 degrees", () => {
  expect(scaleBar(5, 90, 1000)?.label).toBe("1 m");
  expect(scaleBar(5, 90, 1000)?.width).toBeCloseTo(100);
  expect(scaleBar(5, 90, 2000)?.label).toBe("50 cm");
  expect(scaleBar(2.5, 90, 1000)?.width).toBeCloseTo(100);
  expect(scaleBar(5, 90, 0)).toBeNull();
});
