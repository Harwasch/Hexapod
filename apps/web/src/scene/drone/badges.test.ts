import { expect, it } from "vitest";
import { badge, type Label } from "./badges";

const rectangle = (x: number, y: number, w: number, h: number) => [
  { x, y },
  { x: x + w, y },
  { x: x + w, y: y + h },
  { x, y: y + h },
];
it("keeps all five measurements off the marker in a phone-sized room", () => {
  const occupied: Label[] = [{ x: 155, y: 391, half: 30, rise: 26 }];
  for (const [kind, width, ring] of [
    ["found", 53, rectangle(239, 345, 92, 50)],
    ["avoid", 49, rectangle(49, 417, 40, 45)],
    ["done", 46, rectangle(88, 345, 86, 63)],
    ["scan", 57, rectangle(174, 350, 65, 72)],
    ["mayFly", 57, rectangle(32, 345, 313, 140)],
  ] as const) {
    expect(badge(ring, 390, 496, width, occupied, kind)).toBeDefined();
  }
  expect(occupied).toHaveLength(6);
  for (const a of occupied)
    for (const b of occupied) {
      if (a === b) continue;
      expect(Math.abs(a.x - b.x) >= a.half + b.half || Math.abs(a.y - b.y) >= a.rise + b.rise).toBe(
        true,
      );
    }
  expect(occupied.at(-1)!.y).toBeGreaterThan(450);
});
it("drops a label instead of drawing across the card or over a tiny marker", () => {
  expect(badge(rectangle(80, 120, 20, 20), 200, 100, 50, [], "found")).toBeUndefined();
  expect(
    badge(rectangle(80, 60, 20, 20), 200, 200, 50, [{ x: 90, y: 70, half: 30, rise: 38 }], "found"),
  ).toBeUndefined();
});

it("keeps the scan label between the aircraft and its neighbour in portrait", () => {
  const taken: Label[] = [
    { x: 228, y: 315, half: 30, rise: 26 },
    { x: 135, y: 254, half: 46, rise: 12 },
  ];
  expect(badge(rectangle(175, 269, 70, 71), 390, 708, 57, taken, "scan")).toBeDefined();
});
