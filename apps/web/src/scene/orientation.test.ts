import { expect, test } from "vitest";
import { display, upright } from "./orientation";

const s = Math.SQRT1_2;
// Camera-to-scene poses: translation, then xyzw. ARKit's frame is landscape.
const landscape = [0, 1, 0, 0, 0, 0, 1];
const portrait = [0, 1, 0, 0, 0, -s, s]; // home button down: camera +X points at the floor
const portraitFlipped = [0, 1, 0, 0, 0, s, s];
const upsideDown = [0, 1, 0, 0, 0, 1, 0];
const floor = [0, 1, 0, -s, 0, 0, s]; // looking straight down

test("a portrait phone turns clockwise, landscape stays", () => {
  expect(upright(landscape)).toBe(0);
  expect(upright(portrait)).toBe(90);
  expect(upright(portraitFlipped)).toBe(270);
  expect(upright(upsideDown)).toBe(180);
});

test("looking at the floor or between quadrants keeps the last answer", () => {
  expect(upright(floor, 90)).toBe(90);
  const diagonal = [0, 1, 0, 0, 0, -Math.sin(Math.PI / 8), Math.cos(Math.PI / 8)];
  expect(upright(diagonal, 90)).toBe(90);
  expect(upright(diagonal, 0)).toBe(0);
});

test("video that already arrives portrait is not turned twice", () => {
  expect(display(90, 1920, 1080)).toBe(90);
  expect(display(90, 1080, 1920)).toBe(0);
  expect(display(180, 1920, 1080)).toBe(180);
  expect(display(270, 0, 0)).toBe(270);
});
