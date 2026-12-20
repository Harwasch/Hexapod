import * as T from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { Packet } from "@twin/live";
import type { Context } from "./layers/layer";
import { cameras } from "./layers/cameras";
import { mesh } from "./layers/mesh";
import { agent } from "./layers/agent";
import { live } from "./layers/live";
import { photo } from "./layers/photo";
import type { memory } from "./store";

const factories = { Photo: photo, Mesh: mesh, "Agent model": agent, Cameras: cameras, Live: live };
export type LayerName = keyof typeof factories;
export interface Sample {
  topic: string;
  ms: number;
  received: number;
  drawn: number;
}
export function stage(
  host: HTMLDivElement,
  state: ReturnType<typeof memory>,
  preview: Context["preview"],
) {
  const scene = new T.Scene();
  // Spark filters projected footprints itself. Multisampling the full transparent
  // framebuffer multiplies the cost of blending every overlapping depth sample.
  const renderer = new T.WebGLRenderer({ alpha: true, antialias: false });
  const gl = renderer.getContext() as WebGL2RenderingContext;
  let fence: WebGLSync | null = null;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  host.append(renderer.domElement);
  const camera = new T.PerspectiveCamera(44, 1, 0.025, 150);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, 0.9, 0);
  camera.position.set(6.1, 6.3, 8.2);
  controls.update();
  controls.saveState();
  const grid = new T.GridHelper(36, 72, 0x405060, 0x29323f);
  grid.position.y = -0.14;
  const sun = new T.DirectionalLight(0xfff3db, 1.75);
  sun.position.set(3, 7, 4);
  scene.add(grid, new T.HemisphereLight(0xe4edff, 0xffdecf, 1.82), sun);
  const queue: Sample[] = [];
  const samples: Sample[] = [];
  let request = 0;
  let at: number | null = null;
  function invalidate() {
    if (request) return;
    request = requestAnimationFrame(() => {
      request = 0;
      // Coalesce incoming poses while the last draw is still in flight. In
      // particular, do not queue seconds of stale draws ahead of a Spark sort.
      if (fence) {
        if (gl.clientWaitSync(fence, 0, 0) === gl.TIMEOUT_EXPIRED) {
          invalidate();
          return;
        }
        gl.deleteSync(fence);
      }
      layers.forEach((l) => l.frame?.(at ?? Date.now()));
      renderer.render(scene, camera);
      fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      const drawn = Date.now();
      for (const s of queue) {
        s.drawn = drawn;
        samples.push(s);
      }
      if (samples.length > 12000) samples.splice(0, 6000);
      queue.length = 0;
      host.dataset.cameras = String(layersByName.Cameras.group.userData.active ?? 0);
      host.dataset.keyframes = String(layersByName.Cameras.group.userData.keyframes ?? 0);
      host.dataset.trail = String(layersByName.Cameras.group.userData.trail ?? 0);
      host.dataset.mesh = String(layersByName.Mesh.group.children.length);
    });
  }
  const context = { renderer, camera, state, invalidate, preview };
  const layersByName = Object.fromEntries(
    Object.entries(factories).map(([name, factory]) => [name, factory(context)]),
  ) as Record<LayerName, ReturnType<typeof mesh>>;
  const layers = Object.values(layersByName);
  layers.forEach((l) => scene.add(l.group));
  const resize = new ResizeObserver(() => {
    camera.aspect = host.clientWidth / Math.max(1, host.clientHeight);
    camera.updateProjectionMatrix();
    renderer.setSize(host.clientWidth, host.clientHeight);
    invalidate();
  });
  resize.observe(host);
  controls.addEventListener("change", invalidate);
  const unsubscribe = state.store.subscribe(invalidate);
  return {
    samples,
    coverage() {
      return {
        frames: Number(layersByName.Cameras.group.userData.keyframes ?? 0),
        splats: Number(renderer.domElement.dataset.splats ?? 0),
      };
    },
    reset() {
      controls.reset();
      invalidate();
    },
    seek(ms: number | null) {
      at = ms;
      invalidate();
    },
    visible(name: LayerName, on: boolean) {
      layersByName[name].group.visible = on;
      host.setAttribute("data-" + name.replace(" ", "-").toLowerCase() + "-visible", String(on));
      invalidate();
    },
    packet(id: string, p: Packet, color: number, received: number) {
      layers.forEach((l) => l.packet?.(id, p, color));
      if (p.kind !== "depth") {
        queue.push({ topic: p.kind === "pose" ? "pose" : "mesh", ms: p.ms, received, drawn: 0 });
        invalidate();
      }
    },
    video(id: string, v: HTMLVideoElement) {
      layers.forEach((l) => l.video?.(id, v));
    },
    leave(id: string) {
      layers.forEach((l) => l.leave?.(id));
      invalidate();
    },
    dispose() {
      unsubscribe();
      resize.disconnect();
      controls.dispose();
      cancelAnimationFrame(request);
      if (fence) gl.deleteSync(fence);
      void Promise.all(layers.map(async (l) => l.dispose?.())).then(() => renderer.dispose());
      grid.dispose();
      renderer.domElement.remove();
    },
  };
}
