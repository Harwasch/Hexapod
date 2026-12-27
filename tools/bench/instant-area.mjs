// CPU reference for a simulated room. Rasterize the indexed geometry Real
// actually submitted, not an estimate based on received anchor counts.
import * as T from "three";
import { movingCameras } from "../../apps/web/src/scene/layers/cameras.ts";
import { real } from "../../apps/web/src/scene/layers/real.ts";
import { meshBundle } from "../../apps/web/src/scene/lod.ts";
import { summary } from "./instant-render.mjs";
export { summary };

const width = 380,
  height = 100;
function raster(geometry) {
  const position = geometry.getAttribute("position"),
    indices = geometry.index;
  const pixels = new Set();
  const x = (i) => 100 * position.getX(indices.getX(i)) + width / 2;
  const y = (i) => 100 * position.getY(indices.getX(i)) + height / 2;
  for (let i = 0; i < indices.count; i += 3) {
    const a = x(i),
      b = y(i),
      c = x(i + 1),
      d = y(i + 1),
      e = x(i + 2),
      f = y(i + 2);
    for (let v = Math.floor(Math.min(b, d, f)); v < Math.max(b, d, f); v++)
      for (let u = Math.floor(Math.min(a, c, e)); u < Math.max(a, c, e); u++) {
        const px = u + 0.5,
          py = v + 0.5;
        const side1 = (c - a) * (py - b) - (d - b) * (px - a);
        const side2 = (e - c) * (py - d) - (f - d) * (px - c);
        const side3 = (a - e) * (py - f) - (b - f) * (px - e);
        if (Math.min(side1, side2, side3) >= 0 || Math.max(side1, side2, side3) <= 0)
          pixels.add(v * width + u);
      }
  }
  return [...pixels];
}

function frameData(photo) {
  const jpeg = Buffer.from(photo, "base64");
  const data = new Uint8Array(26 + jpeg.length);
  const view = new DataView(data.buffer);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 1, true);
  view.setUint16(6, 1, true);
  [0.8, 1.06, 0.5, 0.5].forEach((v, i) => view.setFloat32(8 + 4 * i, v, true));
  view.setUint16(24, 4000, true);
  data.set(jpeg, 26);
  return data.buffer;
}

export async function measure({ messages, poses }, photos, loopback) {
  const wire = messages.map((m) => ({
    ...m,
    bytes: Uint8Array.from(Buffer.from(m.body, "base64")).buffer,
  }));
  const first = [],
    delays = [],
    half = [],
    most = [],
    detail = [];
  const elements = [
    { id: "kf:room:1", class: "keyframe", layer: "photo", pose: [0, 0, 0, 0, 0, 0, 1], version: 1 },
  ];
  const images = photos.map(frameData);
  for (let run = 0; run < 24; run++) {
    let seed = run + 37,
      delivery = 0;
    const arrival = wire.map(({ sent }) => {
      seed = (1664525 * seed + 1013904223) >>> 0;
      delivery = Math.max(delivery, sent + (loopback ? 0 : 50 + (200 * seed) / 2 ** 32));
      return delivery;
    });
    // The lossy pose path is independent of reliable mesh ordering. Pair
    // the same one-way delay across both passes, spanning 50–250 ms.
    const poseDelay = loopback ? 0 : 50 + (200 * (run + 0.5)) / 24;
    const cameras = movingCameras();
    let pose = 0;
    let dirty = true;
    const layer = real({
      state: { at: () => ({ elements }), store: { getState: () => ({ version: 1, scans: [] }) } },
      camera: new T.PerspectiveCamera(),
      renderer: { domElement: { dataset: {} } },
      invalidate() {
        dirty = true;
      },
      lod: Promise.resolve({ version: 0, mesh: [], photoMax: 160 }),
      preview: async (_version, _signal, max) => images[max ? 0 : 1],
    });
    const masks = new WeakMap();
    let index = 0,
      time = 0;
    const covered = new Uint8Array(width * height);
    for (let frame = 0; frame < 1000; frame++) {
      if (!dirty && index < wire.length)
        time = Math.max(time, Math.min(arrival[index], (poses[pose] ?? Infinity) + poseDelay));
      time = (Math.ceil((time * 60) / 1000) * 1000) / 60;
      const start = performance.now();
      let latest;
      while (pose < poses.length && poses[pose] + poseDelay <= time) {
        latest = poses[pose++];
        cameras.packet(
          "room",
          { kind: "pose", ms: latest, values: [latest / 2000, 0, 0, 0, 0, 0, 1] },
          0,
        );
      }
      cameras.frame();
      while (index < wire.length && arrival[index] <= time) {
        const { bytes, preview } = wire[index++];
        for (const chunk of meshBundle(bytes)) {
          if (preview) layer.previewMesh("room", chunk);
          else layer.packet("room", chunk, 0);
        }
      }
      dirty = false;
      layer.frame(Infinity);
      await new Promise((done) => setImmediate(done));
      covered.fill(0);
      let full = 0;
      layer.group.traverseVisible((node) => {
        if (!node.isMesh) return;
        if (node.material.colorWrite) {
          if (!masks.has(node.geometry)) masks.set(node.geometry, raster(node.geometry));
          for (const i of masks.get(node.geometry)) covered[i] = 1;
          if (
            node.geometry.index.count === 900 &&
            node.material.uniforms.photoInfo.value[0].x === 640
          )
            full++;
        }
        node.onAfterRender();
      });
      const share = covered.reduce((a, b) => a + b, 0) / covered.length;
      time += performance.now() - start;
      if (latest !== undefined) delays.push(time - latest);
      if (share > 0 && first.length === run) first.push(time);
      if (share >= 0.5 && half.length === run) half.push(time);
      if (share >= 0.9 && most.length === run) most.push(time);
      if (full === 95 && share === 1) {
        detail.push(time);
        break;
      }
      // The next iteration rounds completion up to the next display tick.
      // Do not charge another refresh on top of the CPU work.
    }
    cameras.dispose();
    layer.dispose();
    if (detail.length !== run + 1) throw Error("Incomplete full mesh or full projection");
  }
  return {
    sends: wire.length,
    firstSurface: summary(first),
    poseDelay: summary(delays),
    visible50: summary(half),
    visible90: summary(most),
    fullDetail: summary(detail),
  };
}
