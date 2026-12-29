import { expect, it } from "vitest";
import { Carried, lookOf, upOf, upright, type Vector } from "./bearing";

const held = { alpha: 0, beta: 90, gamma: 0 };
const close = (got: Vector | null, want: Vector) =>
  got?.forEach((v, i) => expect(v).toBeCloseTo(want[i] ?? NaN, 6));

it("knows which edge is up", () => {
  close(upOf({ alpha: 0, beta: 0, gamma: 0 }), [0, 0, 1]); // flat on a table
  close(upOf(held), [0, 1, 0]); // held up in portrait
  close(upOf({ alpha: 0, beta: 0, gamma: 90 }), [-1, 0, 0]); // on its right edge
  expect(upOf({ alpha: 0, beta: null, gamma: null })).toBeNull();
});

it("turns Safari's gravity the right way up", () => {
  // The same phone held upright: Android reads +9.8 along y, an iPhone -9.8.
  close(upright([0, 9.8, 0.4], held, false), [0, 9.8, 0.4]);
  close(upright([0, -9.8, -0.4], held, true), [0, 9.8, 0.4]);
  // Whatever the browser is, the orientation decides.
  close(upright([0, 9.8, 0.4], held, true), [0, 9.8, 0.4]);
  close(upright([0, -9.8, -0.4], held, false), [0, 9.8, 0.4]);
  // Before the first orientation, the browser does.
  close(upright([0, -9.8, 0], null, true), [0, 9.8, 0]);
  close(upright([0, 9.8, 0], null, false), [0, 9.8, 0]);
});

it("knows where the camera looks", () => {
  expect(lookOf(held)).toMatchObject({ heading: 0 });
  expect(lookOf(held)?.pitch).toBeCloseTo(0);
  // Turned left is anticlockwise, and tipped back looks up.
  expect(lookOf({ ...held, alpha: 90 })?.heading).toBeCloseTo(270);
  expect(lookOf({ ...held, beta: 120 })?.pitch).toBeCloseTo(30);
  expect(lookOf({ alpha: null, beta: 90, gamma: 0 })).toBeNull();
});

it("feels a turn through the shake of walking", () => {
  const walking = new Carried(),
    turning = new Carried();
  for (let ms = 0; ms < 3000; ms += 16) {
    const shake = 60 * Math.sin((ms / 250) * Math.PI);
    walking.turn({ alpha: 0, beta: shake, gamma: 0 }, ms);
    turning.turn({ alpha: 0, beta: shake, gamma: 60 }, ms);
  }
  expect(walking.turnRate).toBeLessThan(25);
  expect(turning.turnRate).toBeGreaterThan(50);
});
