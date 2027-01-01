import type { Sample } from "./sample";
import * as T from "three";
import type { Chunk } from "./lod";
import type { Packet } from "@twin/live";
import type { Context, Layer } from "./layers/layer";
import { scaleBar } from "./scale";
import { cameras } from "./layers/cameras";
import { mesh } from "./layers/mesh";
import { agent } from "./layers/agent";
import { live } from "./layers/live";
import { photo } from "./layers/photo";
import { roomSurfaces } from "./layers/surfaces";
import { real, realPast } from "./layers/real";
import { models } from "./layers/models";
import { grey } from "./layers/mesh";
import { pastMesh } from "./layers/pastMesh";
import type { memory, Snapshot } from "./store";
import { journal } from "./journal";
import { tiles } from "./layers/tiles";
import type { Rotation } from "./orientation";
import { waking } from "./layers/waking";
import { cutaway as cutawayShader, fit, hidden, type Room, type Surface } from "./cutaway";
import { orbit, type Navigation } from "./orbit";
import { drawCamera } from "./draw/camera";
import { frameBudget } from "./frameBudget";
import { gpuBytes, gpuCap } from "./gpuMemory";

// "Photo" is the Real view: the textured mesh. Splat tiles keep their code as a
// hidden layer, in no view and never on by default.
const factories = {
  Photo: real,
  Mesh: mesh,
  "Agent model": agent,
  Cameras: cameras,
  Live: live,
  Splat: photo,
};
export type LayerName = keyof typeof factories;
/** Back at now, the past stays loaded this long, for the next look at it. */
const PAST_KEPT_MS = 60_000;
/** A scan that has sent nothing for this long has paused. */
const QUIET_MS = 1500;
/** Include saved depth grids while they still fill gaps behind live anchors. */
export function reportMesh(host: HTMLElement, drawnMesh: T.Object3D) {
  host.dataset.mesh = String(drawnMesh.children.length);
  host.dataset.meshLod = String((drawnMesh.userData.lod as number | undefined) ?? 0);
}

export function stage(
  host: HTMLDivElement,
  state: ReturnType<typeof memory>,
  preview: Context["preview"],
  read: Context["read"],
  options: Pick<Context, "lod" | "bytes" | "range" | "lodDeadline" | "cameraSource" | "chunk"> = {},
) {
  const scene = new T.Scene();
  // Spark filters projected footprints itself. Multisampling the full transparent
  // framebuffer multiplies the cost of blending every overlapping depth sample.
  const renderer = new T.WebGLRenderer({ alpha: true, antialias: false });
  const gl = renderer.getContext() as WebGL2RenderingContext;
  let fence: WebGLSync | null = null;
  const fullRatio = Math.min(window.devicePixelRatio, 2);
  renderer.setPixelRatio(fullRatio);
  host.append(renderer.domElement);
  // Lower resolution while frames run long back to back; full again once the view rests.
  const budget = frameBudget(fullRatio);
  let restTimer: ReturnType<typeof setTimeout> | undefined;
  /** Where the last frames were drawn from, and when that last changed. */
  const seen = new T.Matrix4();
  let movedAt = -Infinity;
  /** Nothing on screen moves: no gesture, scan, replay, live camera or simulation. */
  function still(now: number) {
    camera.updateMatrixWorld();
    if (!seen.equals(camera.matrixWorld)) {
      seen.copy(camera.matrixWorld);
      movedAt = now;
    }
    return (
      now - movedAt > 250 &&
      now - streamed > QUIET_MS &&
      at === null &&
      !layersByName["Agent model"].group.visible &&
      layersByName.Live.group.children.every((part) => !part.children.length)
    );
  }
  function applyRatio() {
    renderer.setPixelRatio(budget.ratio);
    host.dataset.pixelRatio = String(budget.ratio);
  }
  // GPU memory, measured at rest; layers read it through context.gpu.
  const cap = gpuCap();
  const gpuOver = () => used > cap;
  let used = 0;
  host.dataset.gpuCapMb = String(Math.round(cap / 2 ** 20));
  // A lost context (GPU reset, too much memory, a backgrounded iPhone tab) pauses drawing;
  // three restores its resources when the browser gives the context back.
  renderer.domElement.addEventListener("webglcontextlost", (event) => {
    event.preventDefault();
    host.dataset.contextLost = "true";
    projectLive(true);
  });
  renderer.domElement.addEventListener("webglcontextrestored", () => {
    delete host.dataset.contextLost;
    invalidate();
  });
  const camera = new T.PerspectiveCamera(44, 1, 0.025, 150);
  const ray = new T.Raycaster();
  let cut = false;
  let floor = -0.14;
  let room: Room | null = null;
  /** Nearest visible reconstruction surface under the cursor, skipping cut walls. */
  function pick(ndc: T.Vector2) {
    ray.setFromCamera(ndc, camera);
    const surfaces: T.Object3D[] = [];
    scene.traverseVisible((node) => {
      if (node instanceof T.Mesh && node.userData.pick) surfaces.push(node);
    });
    for (const hit of ray.intersectObjects(surfaces, false)) {
      if (cut && room && hidden(hit.point, camera.position, room)) continue;
      return hit.point.clone();
    }
    // Empty space: the floor, if it is in front of us and not too far.
    const ground = ray.ray.intersectPlane(
      new T.Plane(new T.Vector3(0, 1, 0), -floor),
      new T.Vector3(),
    );
    // A gap in a scan shows the floor far behind it. Turning about that would throw the view.
    const reach = 2 * camera.position.distanceTo(controls.target);
    return ground && ground.distanceTo(camera.position) < reach ? ground : null;
  }
  const controls = orbit(camera, renderer.domElement, pick, () => {
    draw.moved();
    invalidate();
  });
  const draw = drawCamera(camera, controls, host, renderer.domElement, invalidate);
  controls.target.set(0, 0.9, 0);
  camera.position.set(6.1, 6.3, 8.2);
  controls.update();
  controls.saveState();
  renderer.domElement.tabIndex = 0;
  renderer.domElement.setAttribute("aria-label", "Scene orbit");
  renderer.domElement.addEventListener("keydown", (event) => {
    const key = event.key;
    const step = event.shiftKey ? 0.22 : 0.08;
    if (controls.key(event)) {
      event.preventDefault();
      return;
    }
    if (key === "Home") controls.reset();
    else if (key === "ArrowLeft") controls.turn(-step, 0);
    else if (key === "ArrowRight") controls.turn(step, 0);
    else if (key === "ArrowUp") controls.turn(0, -step);
    else if (key === "ArrowDown") controls.turn(0, step);
    else if (key === "+" || key === "=") controls.zoom(0.9);
    else if (key === "-") controls.zoom(1 / 0.9);
    else return;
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
  let disposed = false;
  let request = 0;
  let at: number | null = null;
  let scale: ReturnType<typeof scaleBar> = null;
  const watchers = new Set<() => void>();
  /** When a scan last sent something to draw. */
  let streamed = -Infinity;
  /** Overlays drawn after the built-in layers (placeScenes/overlay.ts). */
  const extras = new Set<Layer>();
  function projectLive(refreshOnly: boolean) {
    const { Live, Photo, Mesh } = layersByName;
    const scan = Photo.group.visible ? Photo.group : Mesh.group;
    // Cameras stand in the place's own frame, so they say nothing about a scene apart from it.
    const { choices, current } = state.at(Infinity).shown;
    const own = choices.find((c) => c.key === current)?.aligned ?? true;
    const visible =
      own && at === null && Live.group.visible && scan.visible && !host.dataset.contextLost;
    Live.project?.(visible ? scan : undefined, refreshOnly);
  }
  function invalidate() {
    if (disposed || request) return;
    request = requestAnimationFrame((now) => {
      request = 0;
      if (host.dataset.contextLost) return;
      if (budget.frame(now, still(now))) applyRatio();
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
      // The live head is the latest belief, whatever this laptop's clock says.
      // A server clock ahead of ours must not hide fresh photos or chunks.
      // Movers keep wall time so forward predictions stay in the future.
      const head = at ?? Number.POSITIVE_INFINITY;
      const active = review ?? layersByName;
      for (const [name, l] of Object.entries(active)) {
        // mesh.frame skips hidden layers. Still resolve the current anchors for
        // Photo and Agent cuts, including during a seek with Mesh switched off.
        const resolveHidden = name === "Mesh" && cut && !l.group.visible;
        if (resolveHidden) l.group.visible = true;
        l.frame?.(name === "Live" ? time : head);
        if (resolveHidden) l.group.visible = false;
      }
      baseline.frame?.(head);
      extras.forEach((l) => l.frame?.(head));
      // Waking feedback belongs to the live head only, and follows the Live switch.
      wake.group.visible = at === null && layersByName.Live.group.visible;
      const phase = wake.frame();
      if (phase !== (host.dataset.waking ?? null)) {
        if (phase) host.dataset.waking = phase;
        else delete host.dataset.waking;
      }

      if (cut) bounds();
      cutaway.update(cut, camera.position, room);
      surfaces.group.visible = at === null && active.Photo.group.visible;
      surfaces.hide(state.at(head).shown.hidden);
      const saved = layersByName.Photo;
      if (surfaces.group.visible && saved.shows) surfaces.settle(saved.shows, saved.shown?.());
      // Resolve the final scan transforms after place overlays. Current video
      // belongs only to the live head, never to replay or the simulator.
      projectLive(false);
      renderer.render(scene, camera);
      draw.painted();
      // Pending scans have no world position. Show their measured triangles
      // through the latest local camera in an isolated depth buffer region.
      const holding = surfaces.group.visible ? surfaces.holding() : undefined;
      const latest = holding?.children.at(-1);
      if (holding && latest) {
        host.dataset.aligning = "true";
        localCamera.position.copy(latest.position);
        localCamera.quaternion.copy(latest.quaternion);
        const width = Math.min(300, Math.floor(host.clientWidth * 0.4));
        const height = Math.round(width * 0.75);
        renderer.setViewport(16, 76, width, height);
        renderer.setScissor(16, 76, width, height);
        renderer.setScissorTest(true);
        renderer.render(holding, localCamera);
        renderer.setScissorTest(false);
        renderer.setViewport(0, 0, host.clientWidth, host.clientHeight);
      } else delete host.dataset.aligning;
      const next = scaleBar(
        camera.position.distanceTo(controls.target),
        camera.getEffectiveFOV(),
        host.clientHeight,
      );
      if (next?.width !== scale?.width || next?.label !== scale?.label) {
        scale = next;
        watchers.forEach((update) => update());
      }
      fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      clearTimeout(restTimer);
      restTimer = setTimeout(function rest() {
        if (disposed) return;
        // A scan arriving pauses for a moment all the time. Going to full resolution in every
        // pause and back would make the whole picture blink.
        const quiet = performance.now() - streamed;
        if (quiet < QUIET_MS) {
          restTimer = setTimeout(rest, QUIET_MS - quiet);
          return;
        }
        const wasOver = gpuOver();
        used = gpuBytes(scene);
        host.dataset.gpuMb = String(Math.round(used / 2 ** 20));
        // Re-evaluate paused layers even if the pixel ratio stayed fixed.
        if (wasOver !== gpuOver()) invalidate();
        if (budget.rest()) {
          applyRatio();
          invalidate();
        }
      }, 250);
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
      host.dataset.cameras = String(active.Live.group.userData.active ?? 0);
      host.dataset.keyframes = String(active.Cameras.group.userData.keyframes ?? 0);
      host.dataset.trail = String(active.Live.group.userData.trail ?? 0);
      // The chunks on screen: Shape's, or with Shape off the ones under Real's photos.
      const drawnMesh: T.Object3D =
        active.Mesh.group.visible || !active.Photo.group.visible
          ? active.Mesh.group
          : ((active.Photo.group.userData.mesh as T.Group | undefined) ?? active.Mesh.group);
      reportMesh(host, drawnMesh);
      host.dataset.thumbnails = String(active.Photo.group.userData.thumbnails ?? 0);
    });
  }
  const cutaway = cutawayShader();
  const surfaces = roomSurfaces(
    invalidate,
    cutaway,
    () => state.store.getState().version,
    (look, picture) => {
      streamed = performance.now();
      layersByName.Mesh.look?.(look, picture);
      layersByName.Photo.look?.(look, picture);
    },
  );
  const localCamera = new T.PerspectiveCamera(55, 4 / 3, 0.025, 150);
  scene.add(surfaces.group);
  const context: Context = {
    renderer,
    camera,
    state,
    invalidate,
    preview,
    read,
    cutaway,
    gpu: { over: gpuOver, used: () => used, cap },
    models: models(),
    ...options,
  };
  const layersByName = Object.fromEntries(
    Object.entries(factories).map(([name, factory]) => [name, factory(context)]),
  ) as Record<LayerName, Layer>;
  layersByName.Splat.group.visible = false;
  let measured: number[] | undefined;
  function bounds() {
    const group = (review ?? layersByName).Mesh.group;
    // A replacement anchor or LOD has a new node even when the count is unchanged.
    const previous = measured;
    if (
      previous?.length === group.children.length &&
      group.children.every((child, i) => previous[i] === child.id)
    )
      return;
    measured = group.children.map((child) => child.id);
    const box = new T.Box3();
    const surfaces: Surface[] = [];
    group.updateWorldMatrix(true, true);
    group.traverse((node) => {
      if (!(node instanceof T.Mesh) || !node.userData.pick) return;
      const geometry = node.geometry as T.BufferGeometry;
      // Only the fallback keyframe depth grids carry photo UVs. Their noisy
      // depth must not fabricate room planes or alter the inferred floor.
      if (geometry.hasAttribute("uv")) return;
      if (!geometry.boundingBox) geometry.computeBoundingBox();
      if (geometry.boundingBox)
        box.union(geometry.boundingBox.clone().applyMatrix4(node.matrixWorld));
      surfaces.push({
        position: geometry.getAttribute("position").array,
        index: geometry.index?.array,
        matrix: node.matrixWorld,
      });
    });
    room = box.isEmpty() ? null : fit(surfaces, box);
    floor = room?.floor ?? grid.position.y;
    host.dataset.floor = floor.toFixed(2);
    if (room?.ceiling == null) delete host.dataset.ceiling;
    else host.dataset.ceiling = room.ceiling.toFixed(2);
    host.dataset.walls = String(room?.walls.length ?? 0);
  }
  const layers = Object.values(layersByName);
  const baseline = tiles(context);
  scene.add(baseline.group);
  const wake = waking(
    context,
    () =>
      layersByName.Mesh.group.children.length > 0 ||
      Number((layersByName.Photo.group.userData.mesh as T.Group | undefined)?.children.length) > 0,
  );
  scene.add(wake.group);
  // The past has its own layers, so the live ones are never rewound: they keep everything they
  // drew, and going back to now only puts them back in the scene. Stepping through the past
  // reuses these. Layers that hold nothing by time (Splat, Agent model) are shared.
  const timed = ["Photo", "Mesh", "Cameras", "Live"] as const;
  const createPast = () => ({
    ...layersByName,
    Photo: realPast(context),
    Mesh: pastMesh(context, grey(context)),
    Cameras: cameras(context),
    Live: live(context),
  });
  /** On screen while time is in the past; `kept` outlives it for a while. */
  let review: ReturnType<typeof createPast> | null = null;
  let kept: ReturnType<typeof createPast> | null = null;
  let keptTimer: ReturnType<typeof setTimeout> | undefined;
  const replayed = new Set<string>();
  function clearPast() {
    clearTimeout(keptTimer);
    for (const name of timed) {
      kept?.[name].group.removeFromParent();
      void kept?.[name].dispose?.();
    }
    review = kept = null;
    replayed.clear();
  }
  layers.forEach((l) => scene.add(l.group));
  const resize = new ResizeObserver(() => {
    draw.resize();
    renderer.setSize(host.clientWidth, host.clientHeight);
    invalidate();
  });
  resize.observe(host);
  const unsubscribe = state.store.subscribe(invalidate);
  return {
    samples,
    draw,
    refreshProjection: () => projectLive(true),
    surfaces,
    scale: () => scale,
    watchScale: (update: () => void) => {
      watchers.add(update);
      return () => {
        watchers.delete(update);
      };
    },
    coverage() {
      return {
        frames: Number((review ?? layersByName).Cameras.group.userData.keyframes ?? 0),
        splats: Number(renderer.domElement.dataset.splats ?? 0),
      };
    },
    reset() {
      if (renderer.domElement.inert) return;
      controls.reset();
      invalidate();
    },
    navigation(style: Navigation) {
      controls.navigation(style);
    },
    /** What the view orbits, in the scene frame (metres): the centre of a Focus area build. */
    centre(): [number, number, number] {
      return [controls.target.x, controls.target.y, controls.target.z];
    },
    /** Put the camera at `eye` looking at `target` (benches and review screenshots). */
    look(eye: number[], target: number[]) {
      camera.position.fromArray(eye);
      controls.target.fromArray(target);
      controls.update();
      draw.moved();
      invalidate();
    },
    seek(ms: number | null, sensors: Snapshot["sensors"] = []) {
      at = ms;
      clearTimeout(keptTimer);
      if (ms !== null) projectLive(true);
      host.dataset.at = ms === null ? "now" : String(ms);
      if (ms === null) {
        if (review) {
          for (const name of timed) {
            scene.remove(review[name].group);
            scene.add(layersByName[name].group);
          }
          review = null;
          keptTimer = setTimeout(clearPast, PAST_KEPT_MS);
        }
      } else {
        const next = (kept ??= createPast());
        if (!review)
          for (const name of timed) {
            next[name].group.visible = layersByName[name].group.visible;
            scene.remove(layersByName[name].group);
            scene.add(next[name].group);
          }
        review = next;
        // Room packets are not in the store: hand over the ones of this instant.
        const entries = packets.replay(ms, sensors);
        for (const id of replayed) next.Live.leave?.(id);
        replayed.clear();
        for (const { id, packet, color } of entries) {
          if (packet.kind !== "pose") continue;
          replayed.add(id);
          next.Live.packet?.(id, packet, color);
        }
        next.Photo.replay(entries);
        next.Mesh.replay(entries);
      }
      invalidate();
    },
    /** Hide walls facing the camera and the ceiling. */
    cutaway(on: boolean) {
      cut = on;
      host.dataset.cutaway = String(on);
      invalidate();
    },
    visible(name: LayerName, on: boolean) {
      layersByName[name].group.visible = on;
      if (review) review[name].group.visible = on;
      if (name === "Mesh") baseline.group.visible = on;
      if (name === "Live" || name === "Photo" || name === "Mesh") projectLive(true);
      host.setAttribute("data-" + name.replace(" ", "-").toLowerCase() + "-visible", String(on));
      invalidate();
    },
    /** A phone entered the room, before its first pose. */
    join(id: string, confirmed: boolean) {
      wake.join(id, performance.now(), confirmed);
    },
    cancelWake(id: string) {
      wake.leave(id);
      invalidate();
    },
    // Transient previews never enter the replay journal.
    previewMesh(id: string, p: Chunk) {
      layersByName.Mesh.previewMesh?.(id, p);
      layersByName.Photo.previewMesh?.(id, p);
    },
    packet(id: string, p: Packet, color: number, received: number, rotation?: Rotation) {
      packets.record(id, p, color);
      if (p.kind !== "pose") streamed = performance.now();
      layers.forEach((l) => l.packet?.(id, p, color));
      wake.packet(id, p, color, rotation);
      if (p.kind !== "depth" && at === null) {
        queue.push({ topic: p.kind === "pose" ? "pose" : "mesh", ms: p.ms, received, drawn: 0 });
        invalidate();
      }
    },
    video(id: string, v?: HTMLVideoElement) {
      if (v) draw.videos.set(id, v);
      else draw.videos.delete(id);
      layers.forEach((l) => l.video?.(id, v));
      wake.video(id, v);
    },
    leave(id: string) {
      surfaces.leave(id);
      layers.forEach((l) => l.leave?.(id));
      wake.leave(id);
      invalidate();
    },
    /**
     * Draw an overlay after the layers. `surfaces` are the drawn Mesh and Photo groups, so
     * an overlay can style or move a scan's nodes. Returns its removal.
     */
    attach<L extends Layer>(make: (context: Context, surfaces: () => T.Object3D[]) => L) {
      const layer = make(context, () => {
        const active = review ?? layersByName;
        return [active.Mesh.group, active.Photo.group];
      });
      extras.add(layer);
      scene.add(layer.group);
      invalidate();
      const remove = () => {
        extras.delete(layer);
        scene.remove(layer.group);
        void layer.dispose?.();
        invalidate();
      };
      return { layer, remove };
    },
    dispose() {
      disposed = true;
      surfaces.reset();
      delete host.dataset.aligning;
      extras.forEach((l) => void l.dispose?.());
      delete host.dataset.waking;
      unsubscribe();
      resize.disconnect();
      controls.dispose();
      cancelAnimationFrame(request);
      clearTimeout(restTimer);
      clearPast();
      void baseline.dispose?.();
      wake.dispose();
      if (fence) gl.deleteSync(fence);
      void Promise.all(layers.map(async (l) => l.dispose?.())).then(() => {
        renderer.dispose();
        // Its memory goes now, not when the browser gets round to it.
        renderer.forceContextLoss();
      });
      grid.dispose();
      renderer.domElement.remove();
    },
  };
}
