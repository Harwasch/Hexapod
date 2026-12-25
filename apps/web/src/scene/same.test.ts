import { expect, test } from "vitest";
import { same } from "./same";

test("rows compare by value and media by identity", () => {
  class Track {
    id = 1;
  }
  const track = new Track();
  expect(same({ a: 1, b: [1, { c: "x" }], t: track }, { a: 1, b: [1, { c: "x" }], t: track })).toBe(
    true,
  );
  expect(same({ a: 1 }, { a: 2 })).toBe(false);
  expect(same({ a: 1 }, { a: 1, b: undefined })).toBe(false);
  expect(same([1, 2], { 0: 1, 1: 2 })).toBe(false);
  expect(same({ t: track }, { t: new Track() })).toBe(false);
  expect(same(NaN, NaN)).toBe(true);
  expect(same(Infinity, Infinity)).toBe(true);
});
