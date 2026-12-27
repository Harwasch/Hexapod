import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Mesh, MeshBasicMaterial } from "three";
import { memory, type Element, type Snapshot } from "../store";
import type { Context } from "./layer";
import { live } from "./live";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

function fixture() {
  const state = memory();
  const invalidate = vi.fn();
  const layer = live({
    state,
    invalidate,
    renderer: { domElement: new EventTarget() },
  } as unknown as Context);
  const seen = {
    id: "seen-a",
    layer: "live",
    class: "person",
    provenance: "observed",
    createdAt: new Date(0).toISOString(),
    pose: [1, 0, 2, 0, 0, 0, 1],
  } as Element;
  const other = { ...seen, id: "other", class: "pet" };
  state.store.setState({ elements: [seen, other] });
  const frame = (ms: number) => layer.frame!(ms);
  const figure = () => layer.group.children.find((item) => item.position.x === 1);
  const opacity = () => ((figure()!.children[0] as Mesh).material as MeshBasicMaterial).opacity;
  return { layer, invalidate, frame, figure, opacity, state, seen, other };
}

test("single-camera observations stay dim until a minute, with only two redraws", () => {
  const { layer, frame, figure, opacity, invalidate } = fixture();
  frame(0);
  const person = figure();
  expect(opacity()).toBe(1);
  vi.advanceTimersByTime(4000);
  expect(invalidate).toHaveBeenCalledOnce();
  frame(4000);
  expect(opacity()).toBeCloseTo(0.45);
  vi.advanceTimersByTime(55000);
  expect(invalidate).toHaveBeenCalledOnce();
  frame(59000);
  expect(figure()).toBe(person);
  expect(person!.position.toArray()).toEqual([1, 0, 2]);
  expect(opacity()).toBeCloseTo(0.45);
  vi.advanceTimersByTime(1000);
  expect(invalidate).toHaveBeenCalledTimes(2);
  frame(60000);
  expect(layer.group.children).not.toContain(person);
  expect(layer.group.children).toHaveLength(3);
  expect(vi.getTimerCount()).toBe(0);
  void layer.dispose?.();
});

test("no redraw while hidden, after removal, or with only legacy figures", () => {
  const { layer, frame, invalidate, state, other } = fixture();
  frame(0);
  layer.group.visible = false;
  vi.advanceTimersByTime(4000);
  expect(invalidate).not.toHaveBeenCalled();
  frame(4000);
  expect(vi.getTimerCount()).toBe(0);
  layer.group.visible = true;
  frame(5000);
  expect(vi.getTimerCount()).toBe(1);
  state.store.setState({ elements: [other] });
  frame(5100);
  expect(vi.getTimerCount()).toBe(0);
  void layer.dispose?.();
});

test("paused replay ages from the selected time and can seek backwards", () => {
  const { layer, frame, opacity, invalidate, state, seen } = fixture();
  state.store.setState({ review: { elements: [seen], events: [] } as unknown as Snapshot });
  frame(25000);
  expect(opacity()).toBeCloseTo(0.45);
  vi.advanceTimersByTime(90000);
  frame(25000);
  expect(opacity()).toBeCloseTo(0.45);
  expect(vi.getTimerCount()).toBe(0);
  expect(invalidate).not.toHaveBeenCalled();
  frame(61000);
  expect(layer.group.children).toHaveLength(2);
  frame(1000);
  expect(opacity()).toBe(1);
  expect(vi.getTimerCount()).toBe(0);
  void layer.dispose?.();
});
