import { expect, test, vi } from "vitest";
import type { Mesh, MeshBasicMaterial } from "three";
import { memory, type Element } from "../store";
import type { Context } from "./layer";
import { live } from "./live";

test("only single-camera figures fade at their observed pose, even without packets", () => {
  vi.useFakeTimers();
  const state = memory();
  const invalidate = vi.fn();
  const layer = live({
    state,
    invalidate,
    renderer: { domElement: new EventTarget() },
  } as unknown as Context);
  try {
    const seen = {
      id: "seen-a",
      layer: "live",
      class: "person",
      provenance: "observed",
      createdAt: new Date(0).toISOString(),
      pose: [1, 0, 2, 0, 0, 0, 1],
    } as Element;
    state.store.setState({ elements: [seen, { ...seen, id: "other", class: "pet" }] });
    layer.frame!(0);
    const [person, pet] = layer.group.children.slice(-2);
    vi.advanceTimersByTime(4100);
    expect(invalidate).toHaveBeenCalledOnce();
    layer.frame!(10000);
    expect(person!.position.toArray()).toEqual([1, 0, 2]);
    const ring = person!.children[0] as Mesh;
    expect((ring.material as MeshBasicMaterial).opacity).toBeCloseTo(0.5);
    layer.frame!(16000);
    expect(layer.group.children).not.toContain(person);
    expect(layer.group.children).toContain(pet);
    expect(vi.getTimerCount()).toBe(0);
    layer.frame!(1000);
    expect(layer.group.children).toHaveLength(4);
  } finally {
    void layer.dispose?.();
    vi.useRealTimers();
  }
});
