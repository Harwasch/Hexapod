import { renderHook } from "@testing-library/react";
import { PerspectiveCamera, Vector3 } from "three";
import { afterEach, expect, it, vi } from "vitest";
import { sample } from "./cardFrame";
import { memory } from "./store";
import type { join } from "./room";
import { useRoomFraming } from "./useRoomFraming";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function surface(width: number) {
  const position = [0, width].flatMap((x) =>
    [0, 2].flatMap((y) => [0, 3].flatMap((z) => [x, y, z])),
  );
  return [{ position }];
}

function setup(width: number, height: number, span: number) {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      notify: () => void;
      constructor(notify: () => void) {
        this.notify = notify;
      }
      observe() {
        this.notify();
      }
      disconnect = vi.fn();
    },
  );
  const host = { current: document.createElement("div") };
  const room = document.createElement("div");
  room.className = "room";
  room.append(host.current);
  Object.defineProperties(host.current, {
    clientWidth: { value: width },
    clientHeight: { value: height },
  });
  let rows = surface(span);
  const look = vi.fn<(eye: number[], target: number[]) => void>();
  let frame: () => void = vi.fn();
  const session = {
    state: memory(),
    view: {
      look,
      liveSurface: () => rows,
      watchFrame: (cb: () => void) => {
        frame = cb;
        return vi.fn();
      },
    },
  } as unknown as ReturnType<typeof join>;
  renderHook(() => useRoomFraming(host, session, width < 700));
  return {
    look,
    simulate: (span: number) => {
      room.dataset.sim = "true";
      rows = surface(span);
      frame();
    },
    resize: (span: number) => {
      rows = surface(span);
      frame();
    },
    distance: () => {
      const [eye, target] = look.mock.calls.at(-1)!;
      return new Vector3().fromArray(eye).distanceTo(new Vector3().fromArray(target));
    },
  };
}

it("eases measured desktop updates and never zooms back in while growing", () => {
  const { look, resize, distance } = setup(1440, 780, 4);
  const start = distance();
  resize(10);
  vi.advanceTimersByTime(500);
  expect(look).toHaveBeenCalledOnce();
  vi.advanceTimersByTime(100);
  const middle = distance();
  expect(middle).toBeGreaterThan(start);
  vi.advanceTimersByTime(250);
  const end = distance();
  expect(end).toBeGreaterThan(middle);
  resize(4);
  vi.advanceTimersByTime(850);
  expect(distance()).toBeCloseTo(end);
});

it.each([
  [844, 4, false],
  [420, 8, false],
  [768, 7, true],
] as const)(
  "leaves 16px for each side at height %i and span %i, Simulate %s",
  (height, span, sim) => {
    const { look, simulate } = setup(390, height, sim ? 4 : span);
    if (sim) simulate(span);
    expect(look).toHaveBeenCalled();
    const [eye, target] = look.mock.calls.at(-1)!;
    const camera = new PerspectiveCamera(44, 390 / height, 0.025, 150);
    camera.position.fromArray(eye);
    camera.lookAt(new Vector3().fromArray(target));
    camera.updateMatrixWorld();
    const projected = sample(surface(span)).map((p) => 195 * (1 + p.project(camera).x));
    expect(Math.min(...projected)).toBeCloseTo(16, 1);
    expect(Math.max(...projected)).toBeCloseTo(374, 1);
  },
);
