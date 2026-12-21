import * as T from "three";
import { decode, type Packet } from "@twin/live";
import type { Factory } from "./layer";
import { depthPatch } from "./patch";

type Chunk = Extract<Packet, { kind: "add" | "update" }>;
function triangles(p: Chunk) {
  if (!p.values.every(Number.isFinite)) throw Error("Invalid mesh");
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute(p.values, 3));
  geometry.setIndex(p.indices);
  return geometry;
}

export const mesh: Factory = ({ state, preview, invalidate }) => {
  const group = new T.Group();
  const anchors = new Map<string, () => void>();
  const edgeMaterial = new T.LineBasicMaterial({
    color: 0xf9faff,
    transparent: true,
    opacity: 0.22,
    depthWrite: false,
  });
  function draw(key: string, geometry: T.BufferGeometry, color: number, pose?: number[]) {
    const surface = new T.Mesh(
      geometry,
      new T.MeshStandardMaterial({
        color: color || 0xe9edf2,
        side: T.DoubleSide,
        flatShading: true,
        roughness: 0.95,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      }),
    );
    if (pose) {
      surface.position.fromArray(pose);
      surface.quaternion.fromArray(pose, 3).normalize();
    }
    const wire = new T.LineSegments(new T.WireframeGeometry(geometry), edgeMaterial);
    surface.add(wire);
    group.add(surface);
    anchors.set(key, () => {
      group.remove(surface);
      geometry.dispose();
      surface.material.dispose();
      wire.geometry.dispose();
    });
  }
  const saved = new Map<string, { version: number; abort: AbortController }>();
  let pending = 0;
  let closed = false;
  const raw = new Set<string>();
  return {
    group,
    frame(ms) {
      if (!group.visible) return;
      const rows = state.at(ms).elements;
      const chunks = rows.filter((e) => e.layer === "mesh" && e.class === "chunk");
      // Use measured depth surfaces for older scans with no anchor archive.
      const wanted = new Map(
        (raw.size || chunks.length
          ? chunks
          : rows.filter((e) => e.layer === "photo" && e.class === "keyframe")
        ).map((e) => [e.id, e]),
      );
      for (const [id, job] of saved)
        if (wanted.get(id)?.version !== job.version) {
          job.abort.abort();
          saved.delete(id);
          anchors.get(id)?.();
          anchors.delete(id);
        }
      for (const [id, e] of wanted) {
        if (pending >= 2) break;
        if (saved.has(id)) continue;
        const abort = new AbortController();
        saved.set(id, { version: e.version, abort });
        pending++;
        void preview(e.version, abort.signal)
          .then((bytes) => {
            if (abort.signal.aborted) return;
            if (e.layer === "photo") draw(id, depthPatch(bytes).geometry, 0xb4c6d8, e.pose);
            else {
              const p = decode(new Uint8Array(bytes));
              if (p.kind === "add" || p.kind === "update") draw(id, triangles(p), p.color, e.pose);
            }
          })
          .catch(() => {
            /* A corrupt revision must not break the remaining anchors. */
          })
          .finally(() => {
            pending--;
            if (!closed) invalidate();
          });
      }
    },
    packet(id, p) {
      if (!("anchor" in p)) return;
      const key = "\0live:" + id + ":" + String(p.anchor);
      anchors.get(key)?.();
      anchors.delete(key);
      if (p.kind === "remove") {
        raw.delete(key);
        return;
      }
      raw.add(key);
      draw(key, triangles(p), p.color);
    },
    dispose() {
      closed = true;
      saved.forEach((job) => job.abort.abort());
      anchors.forEach((remove) => remove());
      edgeMaterial.dispose();
    },
  };
};
