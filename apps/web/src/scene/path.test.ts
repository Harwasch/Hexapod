import { expect, test } from "vitest";
import { onPath, readMark } from "./path";

const s = Math.SQRT1_2;
// The same numbers as test_a_mark_reads_the_same_on_the_website (tools/live/tests/test_track.py).
const mark = { sensor: "a", told: [1, 0, 0], centre: [2, 0, 1], swing: [0, s, 0, s], factor: 1.1 };

test("a pose moves onto the corrected path", () => {
  const moved = onPath([2, 0.5, 0, 0, 0, 0, 1], mark);
  [2, 0.55, -0.1, 0, s, 0, s].forEach((v, i) => {
    expect(moved[i]).toBeCloseTo(v, 6);
  });
});

test("without a correction the phone's own pose stays", () => {
  expect(onPath([1, 2, 3, 0, 0, 0, 1], undefined)).toEqual([1, 2, 3, 0, 0, 0, 1]);
});

test("a malformed correction is ignored", () => {
  expect(readMark(JSON.stringify(mark))).toEqual(mark);
  for (const wrong of [
    { sensor: 1 },
    { told: [1, 2] },
    { centre: [0, null, 0] },
    { swing: [0, 0, 0, 0] },
    { factor: 9 },
  ])
    expect(readMark(JSON.stringify({ ...mark, ...wrong }))).toBeNull();
});
