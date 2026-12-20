import * as T from "three";
import type { Factory } from "./layer";

export const mesh: Factory = () => {
  const group = new T.Group();
  const anchors = new Map<string, () => void>();
  const edgeMaterial = new T.LineBasicMaterial({
    color: 0xf9faff,
    transparent: true,
    opacity: 0.22,
    depthWrite: false,
  });
  return {
    group,
    packet(id, p) {
      if (!("anchor" in p)) return;
      const key = id + ":" + String(p.anchor);
      anchors.get(key)?.();
      anchors.delete(key);
      if (p.kind === "remove") return;
      const geometry = new T.BufferGeometry();
      geometry.setAttribute("position", new T.Float32BufferAttribute(p.values, 3));
      geometry.setIndex(p.indices);
      const surface = new T.Mesh(
        geometry,
        new T.MeshStandardMaterial({
          color: p.color || 0xe9edf2,
          side: T.DoubleSide,
          flatShading: true,
          roughness: 0.95,
          polygonOffset: true,
          polygonOffsetFactor: 1,
          polygonOffsetUnits: 1,
        }),
      );
      const wire = new T.LineSegments(new T.WireframeGeometry(geometry), edgeMaterial);
      surface.add(wire);
      group.add(surface);
      anchors.set(key, () => {
        group.remove(surface);
        geometry.dispose();
        surface.material.dispose();
        wire.geometry.dispose();
      });
    },
    dispose() {
      anchors.forEach((remove) => remove());
      edgeMaterial.dispose();
    },
  };
};
