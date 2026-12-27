import { afterEach, expect, test } from "vitest";
import { assignColours, COLOURS, colourOf, paint } from "./colours";

afterEach(() => localStorage.clear());
const place = (id: string, day: number) => ({ id, createdAt: `2026-12-${String(day)}T12:00:00Z` });
const luminance = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

test("every colour keeps its text readable", () => {
  for (const { field, ink } of COLOURS) {
    const [a, b] = [luminance(field), luminance(ink)].sort((x, y) => y - x) as [number, number];
    expect((a + 0.05) / (b + 0.05), field).toBeGreaterThan(4.5);
  }
});

test("a place keeps its colour when others come, go or re-sort", () => {
  const [a, b, c, d] = [place("a", 1), place("b", 2), place("c", 3), place("d", 4)];
  const first = assignColours([c, a, b]);
  expect(new Set(["a", "b", "c"].map(first)).size).toBe(3);
  const before = first("c");
  const next = assignColours([d, c, b]);
  expect(next("c")).toBe(before);
  expect(colourOf("c")).toBe(before);
  // The new place takes the colour the deleted one gave back.
  expect(next("d")).toBe(first("a"));
});

test("a place opened by link has a colour, and the page wears it", () => {
  const colour = colourOf("never-listed");
  expect(colourOf("never-listed")).toBe(colour);
  paint(colour);
  expect(document.documentElement.style.getPropertyValue("--field")).toBe(colour.field);
});
