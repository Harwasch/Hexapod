import { Vector2, type Camera } from "three";
import { memory, type Snapshot } from "../store";
import { cutaway } from "../cutaway";
import { gpuBytes } from "../gpuMemory";
import type { Context } from "../layers/layer";
import { models } from "../layers/models";
import { release } from "../layers/meshLod";
import { realPast } from "../layers/real";
import { roomBounds } from "./bounds";

export interface Instant {
  t: number;
  snapshot: Snapshot;
}

/** Independent scene graphs. Sharing the live cache would reparent its meshes. */
function side(context: Context, { t, snapshot }: Instant) {
  const state = memory();
  state.store.setState({ review: snapshot, scans: snapshot.scans ?? [] });
  const cache = models();
  const walls = cutaway();
  const photo = realPast({ ...context, state, models: cache, cutaway: walls });
  const bounds = roomBounds();
  return {
    draw(camera: Camera, cut: boolean) {
      photo.frame(t);
      if (cut) walls.update(true, camera.position, bounds({ Photo: photo, Mesh: photo.shape }));
      else walls.update(false, camera.position, null);
      context.renderer.render(photo.group, camera);
      let visible = false;
      photo.group.traverseVisible((node) => {
        if (node.userData.pick) visible = true;
      });
      return visible;
    },
    bytes: () => gpuBytes(photo.group),
    dispose() {
      for (const read of cache.reads.values()) read.abort();
      photo.dispose();
      for (const { node } of cache.tiles.values()) release(node);
      cache.tiles.clear();
    },
  };
}

/** Both dates use the full viewport and the same camera. Only the scissor changes. */
export function comparison(context: Context, left: Instant, right: Instant) {
  const a = side(context, left),
    b = side(context, right);
  const { renderer, invalidate } = context;
  const size = new Vector2();
  let split = 0.5;
  return {
    split(percent: number) {
      split = percent / 100;
      invalidate();
    },
    render(camera: Camera, cut: boolean) {
      const { x: w, y: h } = renderer.getSize(size);
      const x = Math.round(w * split);
      renderer.setScissorTest(true);
      try {
        renderer.setScissor(0, 0, x, h);
        const first = a.draw(camera, cut);
        renderer.setScissor(x, 0, w - x, h);
        const second = b.draw(camera, cut);
        renderer.domElement.dataset.compare = first && second ? "ready" : "waiting";
      } finally {
        renderer.setScissorTest(false);
      }
    },
    bytes: () => a.bytes() + b.bytes(),
    dispose() {
      a.dispose();
      b.dispose();
      delete renderer.domElement.dataset.compare;
    },
  };
}
