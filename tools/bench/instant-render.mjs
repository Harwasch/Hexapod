import * as T from "three";
import { encode } from "../../packages/live/src/index.ts";
import { roomSurfaces } from "../../apps/web/src/scene/layers/surfaces.ts";

const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const now = () => performance.now();
export function summary(values) {
  values.sort((a, b) => a - b);
  const n = values.length;
  return {
    n,
    medianMs: (values[Math.floor((n - 1) / 2)] + values[Math.floor(n / 2)]) / 2,
    p95Ms: values[Math.ceil(n * 0.95) - 1],
  };
}

// Trace the centre sample through the same indexed triangles and interpolate
// their UVs. This fallback measures one CPU pixel, excluding WebGL and vsync.
function cpuPixel(group, camera, pixel) {
  group.updateMatrixWorld();
  const ray = new T.Raycaster();
  ray.setFromCamera(new T.Vector2(), camera);
  const hit = ray.intersectObject(group)[0];
  const { data, width, height } = hit.object.material.map.image;
  const i = 4 * (Math.floor(hit.uv.x * width) + width * Math.floor(hit.uv.y * height));
  pixel.set(data.subarray(i, i + 4));
}

export async function simulate({ cpu, loopback, photos }) {
  const camera = new T.PerspectiveCamera(44, 4 / 3, 0.025, 150);
  const renderer = cpu ? null : new T.WebGLRenderer();
  renderer?.setSize(640, 480);
  if (renderer) document.body.append(renderer.domElement);
  const pixel = new Uint8Array(4);
  // Reproducible synthetic warm ranges from the study A4, in ms. A viewer
  // already in the paired room. Loopback removes all three simulated waits.
  let seed = 37;
  const delay = async (min, max) => {
    if (loopback) return;
    seed = (1664525 * seed + 1013904223) >>> 0;
    await wait(min + ((max - min) * seed) / 2 ** 32);
  };
  const first = [],
    following = [],
    draw = [];
  for (let i = 0; i < 24; i++) {
    let dirty;
    const surface = roomSurfaces(() => {
      dirty = true;
    });
    const record = now();
    await delay(200, 500); // first-view grant
    await delay(200, 700); // data channel
    for (let view = 0; view < 2; view++) {
      const accepted = now();
      const ms = i * 1000 + view * 500;
      const depth = encode({
        kind: "depth",
        ms,
        width: 80,
        height: 60,
        indices: Array(4800).fill(view ? 1600 : 2000),
      });
      const still = new TextEncoder().encode(
        JSON.stringify({
          ms,
          k: [0.8, 1.06, 0.5, 0.5],
          pose: [0, 0, 0, 0, 0, 0, 1],
          jpeg: photos[view],
        }),
      );
      if (Math.max(depth.length, still.length) >= 15 * 1024) throw Error("Oversize sample");
      await delay(50, 250); // reliable pair
      const received = now();
      dirty = false;
      await surface.receive("sensor:sim", "connected", "depth", depth);
      await surface.receive("sensor:sim", "connected", view ? "surface.v1" : "still", still);
      if (!dirty) throw Error("No paired surface");
      if (renderer) {
        await new Promise((done) => requestAnimationFrame(done));
        renderer.render(surface.group, camera);
        const gl = renderer.getContext();
        gl.readPixels(320, 240, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
      } else cpuPixel(surface.group, camera, pixel);
      const drawn = now();
      // The nearer second triangle must actually replace red with green.
      if (pixel[view] <= pixel[1 - view] || pixel[view] <= pixel[2])
        throw Error("Wrong surface colour");
      if (view) following.push(drawn - accepted);
      else first.push(drawn - record);
      draw.push(drawn - received);
    }
    surface.reset();
  }
  renderer?.dispose();
  return {
    recordToColour: summary(first),
    acceptedToColour: summary(following),
    receiveToColour: summary(draw),
  };
}
