import { Vector3, type Group } from "three";
import type { SplatEdit } from "@sparkjsdev/spark";
import { regions, type Cutaway, type Room } from "../cutaway";

/**
 * Splats take no material shader, so Spark cuts them: one global edit of
 * signed distance boxes (cutaway.ts `regions`) that zero the opacity of every
 * splat in a cut wall's slab or above the ceiling band. Rebuilt only when the
 * cut changes, since each change re-runs Spark's splat generation.
 */
export function splatCut(
  group: Group,
  cutaway: Cutaway | undefined,
  invalidate: () => void,
  stats: DOMStringMap,
) {
  let cut: { room: Room | null; eye: Vector3 } = { room: null, eye: new Vector3() };
  let edit: SplatEdit | undefined;
  let started = false;
  let closed = false;
  async function sync() {
    if (!started || closed || !cutaway) return;
    const { SplatEdit, SplatEditSdf, SplatEditSdfType, SplatEditRgbaBlendMode } =
      await import("@sparkjsdev/spark");
    if (closed) return;
    if (!edit) {
      edit = new SplatEdit({ rgbaBlendMode: SplatEditRgbaBlendMode.MULTIPLY, sdfs: [] });
      group.add(edit);
    }
    // One far-off box when nothing is cut keeps Spark's edit table one shape.
    const boxes = cut.room
      ? regions(cut.room, cut.eye)
      : [{ center: new Vector3(0, -1e5, 0), yaw: 0, half: 1 }];
    edit.sdfs = boxes.map(({ center, yaw, half }) => {
      const sdf = new SplatEditSdf({ type: SplatEditSdfType.BOX, opacity: 0 });
      sdf.position.copy(center);
      sdf.rotation.set(0, yaw, 0);
      sdf.scale.setScalar(half);
      return sdf;
    });
    stats.cutSplats = String(cut.room ? boxes.length : 0);
    invalidate();
  }
  const unlisten = cutaway?.listen((room, eye) => {
    cut = { room, eye: eye.clone() };
    void sync();
  });
  return {
    /** Call once the layer has a Spark renderer. */
    start() {
      started = true;
      void sync();
    },
    dispose() {
      closed = true;
      unlisten?.();
    },
  };
}
