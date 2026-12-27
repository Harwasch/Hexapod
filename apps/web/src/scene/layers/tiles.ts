import * as T from "three";
import { provenance, type Element } from "../store";
import type { Factory } from "./layer";

export function release(group: T.Group) {
  group.traverse((node) => {
    if (node instanceof T.Mesh || node instanceof T.Line) {
      const geometry = node.geometry as T.BufferGeometry;
      const material = node.material as T.Material;
      geometry.dispose();
      material.dispose();
    }
  });
  group.removeFromParent();
}

export function compound(e: Pick<Element, "parts" | "provenance">, ghost = false) {
  const group = new T.Group();
  const color = provenance[e.provenance];
  for (const part of e.parts ?? []) {
    const box = new T.BoxGeometry().scale(part.size[0] ?? 1, part.size[1] ?? 1, part.size[2] ?? 1);
    const surface = new T.Mesh(
      box,
      ghost
        ? new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.15, depthWrite: false })
        : new T.MeshStandardMaterial({ color: part.color, roughness: 0.84 }),
    );
    surface.userData.pick = !ghost;
    surface.position.fromArray(part.pose);
    surface.quaternion.fromArray(part.pose, 3).normalize();
    const edge = new T.LineSegments(
      new T.EdgesGeometry(box),
      new T.LineBasicMaterial({
        color,
        transparent: true,
        opacity: ghost ? 0.66 : e.provenance === "observed" ? 0.23 : 1,
      }),
    );
    surface.add(edge);
    group.add(surface);
  }
  return group;
}

export const tiles: Factory = ({ state, cutaway }) => {
  const group = new T.Group();
  const visible = new Map<string, { group: T.Group; version: number }>();
  return {
    group,
    frame(ms) {
      const active = new Set<string>();
      for (const e of state.at(ms).elements) {
        if (e.layer !== "tiles" || !e.parts) continue;
        active.add(e.id);
        const old = visible.get(e.id);
        if (old?.version === e.version) continue;
        if (old) release(old.group);
        const model = compound(e);
        model.traverse((node) => {
          if (node instanceof T.Mesh || node instanceof T.Line)
            cutaway?.apply((node as T.Mesh).material as T.Material);
        });
        group.add(model);
        visible.set(e.id, { group: model, version: e.version });
      }
      for (const [key, item] of visible)
        if (!active.has(key)) {
          release(item.group);
          visible.delete(key);
        }
    },
    dispose() {
      release(group);
    },
  };
};
