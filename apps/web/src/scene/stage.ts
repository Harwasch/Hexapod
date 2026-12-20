import * as T from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { Packet } from "@twin/live";
import type { Context } from "./layers/layer";
import { cameras } from "./layers/cameras";
import { mesh } from "./layers/mesh";
import { agent } from "./layers/agent";
import { live } from "./layers/live";
import { photo } from "./layers/photo";
import type { memory, Snapshot } from "./store";
import { journal } from "./journal";
import { tiles } from "./layers/tiles";

const factories = { Photo: photo, Mesh: mesh, "Agent model": agent, Cameras: cameras, Live: live };
export type LayerName = keyof typeof factories;
export interface Sample {
  topic: string;
  ms: number;
  received: number;
  drawn: number;
  pose?: number[];
  provenance?: string;
  version?: number;
}
export function stage(
  host: HTMLDivElement,
  state: ReturnType<typeof memory>,
  preview: Context["preview"],
  read: Context["read"],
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
  controls.minDistance = 0.3;
  controls.maxDistance = 55;
  renderer.domElement.tabIndex = 0;
  renderer.domElement.setAttribute("aria-label", "Scene orbit");
  renderer.domElement.addEventListener("keydown", (event) => {
    const key = event.key;
    if (key === "Home") controls.reset();
    else if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "+", "=", "-"].includes(key)) {
      const orbit = new T.Spherical().setFromVector3(camera.position.clone().sub(controls.target));
      const step = event.shiftKey ? 0.22 : 0.08;
      if (key === "ArrowLeft") orbit.theta -= step;
      if (key === "ArrowRight") orbit.theta += step;
      if (key === "ArrowUp") orbit.phi -= step;
      if (key === "ArrowDown") orbit.phi += step;
      if (key === "+" || key === "=") orbit.radius *= 0.9;
      if (key === "-") orbit.radius /= 0.9;
      orbit.phi = T.MathUtils.clamp(orbit.phi, 0.04, Math.PI - 0.04);
      camera.position.setFromSpherical(orbit).add(controls.target);
      controls.update();
    } else return;
    event.preventDefault();
  });
  const grid = new T.GridHelper(36, 72, 0x405060, 0x29323f);
  grid.position.y = -0.14;
  const sun = new T.DirectionalLight(0xfff3db, 1.75);
  sun.position.set(3, 7, 4);
  scene.add(grid, new T.HemisphereLight(0xe4edff, 0xffdecf, 1.82), sun);
  const queue: Sample[] = [];
  const samples: Sample[] = [];
  const packets = journal();
  const shown = new Map<string, number>();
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
      const time = at ?? Date.now();
      const active = review ?? layersByName;
      Object.values(active).forEach((l) => l.frame?.(time));
      baseline.frame?.(time);
      // Once observed tiles arrive they replace transient scan mesh at this instant.
      active.Mesh.group.visible = baseline.group.visible && !baseline.group.children.length;
      renderer.render(scene, camera);
      fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      const drawn = Date.now();
      for (const s of queue) {
        s.drawn = drawn;
        samples.push(s);
      }
      const movers = state
        .at(time)
        .elements.filter((e) => e.layer === "live" && (e.class === "person" || e.class === "pet"));
      host.dataset.movers = movers.map((e) => e.class).join(" ");
      host.dataset.moved = String(active.Live.group.userData.moved ?? 0);
      host.dataset.tiles = String(baseline.group.children.length);
      if (at === null && active.Live.group.visible) {
        for (const e of movers) {
          if (shown.get(e.id) === e.version) continue;
          shown.set(e.id, e.version);
          samples.push({
            topic: e.class,
            pose: e.pose,
            version: e.version,
            provenance: e.provenance,
            ms: Date.parse(e.createdAt),
            received: time,
            drawn,
          });
        }
        for (const id of shown.keys()) if (!movers.some((e) => e.id === id)) shown.delete(id);
      }
      if (samples.length > 12000) samples.splice(0, 6000);
      queue.length = 0;
      host.dataset.cameras = String(active.Cameras.group.userData.active ?? 0);
      host.dataset.keyframes = String(active.Cameras.group.userData.keyframes ?? 0);
      host.dataset.trail = String(active.Cameras.group.userData.trail ?? 0);
      host.dataset.mesh = String(active.Mesh.group.children.length);
    });
  }
  const context = { renderer, camera, state, invalidate, preview, read };
  const createLayers = (source = context) =>
    Object.fromEntries(
      Object.entries(factories).map(([name, factory]) => [name, factory(source)]),
    ) as Record<LayerName, ReturnType<typeof mesh>>;
  const layersByName = createLayers();
  const layers = Object.values(layersByName);
  const baseline = tiles(context);
  scene.add(baseline.group);
  let review: ReturnType<typeof createLayers> | null = null;
  function clearReview() {
    if (review)
      for (const layer of [review.Mesh, review.Cameras]) {
        scene.remove(layer.group);
        void layer.dispose?.();
      }
    review = null;
  }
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
        frames: Number((review ?? layersByName).Cameras.group.userData.keyframes ?? 0),
        splats: Number(renderer.domElement.dataset.splats ?? 0),
      };
    },
    reset() {
      controls.reset();
      invalidate();
    },
    seek(ms: number | null, sensors: Snapshot["sensors"] = []) {
      clearReview();
      at = ms;
      host.dataset.at = ms === null ? "now" : String(ms);
      if (ms === null) scene.add(layersByName.Mesh.group, layersByName.Cameras.group);
      else {
        // Durable layers share state.at(ms), including the belief cutoff. Only
        // ephemeral packets need independent replay buffers. Keep Spark alive.
        scene.remove(layersByName.Mesh.group, layersByName.Cameras.group);
        review = { ...layersByName, Mesh: mesh(context), Cameras: cameras(context) };
        review.Cameras.group.visible = layersByName.Cameras.group.visible;
        scene.add(review.Mesh.group, review.Cameras.group);
        for (const { id, packet, color } of packets.replay(ms, sensors)) {
          for (const layer of [review.Cameras, review.Mesh]) layer.packet?.(id, packet, color);
        }
      }
      invalidate();
    },
    visible(name: LayerName, on: boolean) {
      layersByName[name].group.visible = on;
      if (review) review[name].group.visible = on;
      if (name === "Mesh") baseline.group.visible = on;
      host.setAttribute("data-" + name.replace(" ", "-").toLowerCase() + "-visible", String(on));
      invalidate();
    },
    packet(id: string, p: Packet, color: number, received: number) {
      packets.record(id, p, color);
      layers.forEach((l) => l.packet?.(id, p, color));
      if (p.kind !== "depth" && at === null) {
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
      clearReview();
      void baseline.dispose?.();
      if (fence) gl.deleteSync(fence);
      void Promise.all(layers.map(async (l) => l.dispose?.())).then(() => renderer.dispose());
      grid.dispose();
      renderer.domElement.remove();
    },
  };
}
