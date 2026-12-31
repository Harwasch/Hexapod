import * as T from "three";
import type { Context, Layer } from "../layers/layer";
import {
  between,
  ease,
  matrixOf,
  moveTo,
  poseKey,
  sensorOf,
  SLIDE_MS,
  anchorScan,
  type Ground,
  type Move,
  type PlaceScene,
  type Scan,
} from "./pose";

/** How faint an approximately placed scene draws. */
export const FAINT = 0.42;
/** GPS alone is 15 m off: a ring that size leaves the room, and takes the turn handle along. */
const RING_M = 1.5;
/** The last `gl_FragColor = vec4(…, 1.0);` of a fragment shader. */
const OPAQUE = /(gl_FragColor\s*=\s*vec4\([^;]*,\s*)1\.0\);/;
/** Old surfaces of a moved scan are kept on the new pose until the layer replaces them. */
const HOLD_MS = 20_000;
const COLORS: Record<PlaceScene["placement"], number> = {
  approximate: 0xffb400,
  hand: 0x4389ff,
  relocalized: 0x6fd3a0,
  locked: 0xe9edf2,
};

/** One scan's shown pose, between where it was drawn (`from`) and where it now is (`to`). */
interface Motion {
  from: T.Matrix4;
  to: T.Matrix4;
  start: T.Matrix4;
  end: T.Matrix4;
  began: number;
  duration: number;
  until: number;
  /**
   * Rows newer than this store version show the scan at `to`. Null: every current row
   * does, as when a `scene-placed` event arrives after the rows it moved.
   */
  since: number | null;
}
export interface Handles {
  center: { x: number; y: number };
  yaw: { x: number; y: number };
}
interface Faint {
  opacity: number;
  transparent: boolean;
  shader?: string;
  key?: () => string;
}
interface Saved {
  position: T.Vector3;
  quaternion: T.Quaternion;
}

export const reducedMotion = () =>
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

/**
 * Draws each placed scene's ground ring (± its uncertainty), fades approximate scenes and
 * slides or drags a scene's surfaces. It never edits the layers: it finds a scan's drawn
 * nodes by their pose, which each layer sets from the element row it draws.
 */
export function placeOverlay(
  { camera, renderer, state, invalidate }: Context,
  surfaces: () => T.Object3D[],
) {
  const group = new T.Group();
  group.name = "place-scenes";
  const canvas = renderer.domElement;
  let list: PlaceScene[] = [];
  let selected: string | null = null;
  const motions = new Map<string, Motion>();
  const rings = new Map<string, { node: T.Group; radius: number; color: number }>();
  const watchers = new Set<(handles: Handles | null) => void>();
  let last = "";

  let rowSource: unknown;
  let rows = new Map<string, { sensor: string; current: boolean; version: number }>();
  function poses() {
    const elements = state.store.getState().elements;
    if (elements === rowSource) return rows;
    rowSource = elements;
    rows = new Map();
    for (const e of elements) {
      const sensor = sensorOf(e.id);
      if (!sensor) continue;
      const key = poseKey(e.pose, e.pose.slice(3));
      const current = !e.supersededAt;
      if (current || !rows.has(key)) rows.set(key, { sensor, current, version: e.version });
    }
    return rows;
  }
  const scanBySensor = () => {
    const out = new Map<string, { scan: Scan; scene: PlaceScene }>();
    for (const scene of list)
      for (const scan of scene.scans) if (scan.sensorId) out.set(scan.sensorId, { scan, scene });
    return out;
  };

  const shown = new T.Matrix4();
  function display(motion: Motion, now: number, out = new T.Matrix4()) {
    const t = motion.duration > 0 ? (now - motion.began) / motion.duration : 1;
    return t >= 1 ? out.copy(motion.end) : between(motion.start, motion.end, ease(t), out);
  }
  /** The anchor scan's pose as drawn now. */
  function anchorPose(scene: PlaceScene, now = performance.now()) {
    const anchor = anchorScan(scene.scans);
    if (!anchor) return null;
    const motion = motions.get(anchor.id);
    return motion ? display(motion, now) : matrixOf(anchor.pose);
  }
  function groundAt(matrix: T.Matrix4): Ground {
    const e = matrix.elements;
    return { x: e[12], y: e[13], z: e[14], yaw: Math.atan2(e[8], e[10]) };
  }
  const floor = () => Number(canvas.parentElement?.dataset.floor ?? -0.14);

  function ring(scene: PlaceScene) {
    const radius = Math.min(RING_M, Math.max(0.05, scene.uncertaintyM ?? 0.3));
    const color = COLORS[scene.placement];
    let item = rings.get(scene.sceneGroup);
    if (item && (item.radius !== radius || item.color !== color)) {
      dispose(item.node);
      item = undefined;
    }
    if (!item) {
      const node = new T.Group();
      const band = Math.max(0.02, radius * 0.05);
      const edge = new T.Mesh(
        new T.RingGeometry(radius - band, radius, 96).rotateX(-Math.PI / 2),
        new T.MeshBasicMaterial({ color, transparent: true, depthWrite: false }),
      );
      const fill = new T.Mesh(
        new T.CircleGeometry(radius - band, 96).rotateX(-Math.PI / 2),
        new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.08, depthWrite: false }),
      );
      edge.name = "edge";
      node.add(fill, edge);
      node.renderOrder = 2;
      group.add(node);
      item = { node, radius, color };
      rings.set(scene.sceneGroup, item);
    }
    return item;
  }
  function dispose(node: T.Object3D) {
    node.removeFromParent();
    node.traverse((child) => {
      if (child instanceof T.Mesh) {
        const mesh = child as T.Mesh<T.BufferGeometry, T.Material>;
        mesh.geometry.dispose();
        mesh.material.dispose();
      }
    });
  }

  const project = (point: T.Vector3) => {
    point.project(camera);
    return {
      x: Math.round(((point.x + 1) / 2) * canvas.clientWidth),
      y: Math.round(((1 - point.y) / 2) * canvas.clientHeight),
    };
  };
  function handles(now: number): Handles | null {
    const scene = list.find((s) => s.sceneGroup === selected);
    const pose = scene && anchorPose(scene, now);
    if (!scene || !pose) return null;
    const g = groundAt(pose);
    const reach = Math.max(0.6, Math.min(RING_M, scene.uncertaintyM ?? 0.3) + 0.25);
    const y = floor();
    return {
      center: project(new T.Vector3(g.x, y, g.z)),
      yaw: project(new T.Vector3(g.x + reach * Math.sin(g.yaw), y, g.z + reach * Math.cos(g.yaw))),
    };
  }

  const offset = new T.Matrix4();
  const base = new T.Matrix4();
  const scratch = new T.Vector3();
  /** Draw a material lighter (true) or as the layer made it. Returns whether it is faint. */
  function fade(material: T.Material, light: boolean) {
    const was = material.userData.placeFaint as
      { opacity: number; transparent: boolean; shader?: string; key?: () => string } | undefined;
    if (light) {
      if (!was) {
        const saved: Faint = {
          opacity: material.opacity,
          transparent: material.transparent,
        };
        // A shader that writes alpha 1 (the Real view's projected skin) gets a faint alpha.
        if (material instanceof T.ShaderMaterial && OPAQUE.test(material.fragmentShader)) {
          saved.shader = material.fragmentShader;
          const own: () => string = material.customProgramCacheKey.bind(material);
          saved.key = own;
          material.uniforms.placeOpacity = { value: FAINT };
          material.fragmentShader =
            "uniform float placeOpacity;\n" +
            material.fragmentShader.replace(OPAQUE, "$1placeOpacity);");
          material.customProgramCacheKey = () => own() + "-place-faint";
        }
        material.userData.placeFaint = saved;
        material.transparent = true;
        material.needsUpdate = true;
      }
      material.opacity = Math.min(material.opacity, FAINT);
      return true;
    }
    if (was) {
      material.opacity = was.opacity;
      material.transparent = was.transparent;
      if (material instanceof T.ShaderMaterial && was.shader !== undefined && was.key) {
        material.fragmentShader = was.shader;
        material.customProgramCacheKey = was.key;
        delete material.uniforms.placeOpacity;
      }
      material.needsUpdate = true;
      delete material.userData.placeFaint;
    }
    return false;
  }
  function restyle(now: number) {
    const known = poses();
    const owners = scanBySensor();
    let faint = 0;
    // A layer draws a posed node per row: a mesh, or (Real) a group of skinned parts.
    const roots = surfaces().flatMap((root) => {
      const nested = root.userData.mesh as unknown;
      return nested instanceof T.Object3D ? [root, nested] : [root];
    });
    const onScreen = (node: T.Object3D | null): boolean =>
      !node || (node.visible && onScreen(node.parent));
    for (const root of roots)
      for (const node of root.children) {
        if (!(node instanceof T.Mesh) && node.type !== "Group") continue;
        const saved = node.userData.placeBase as Saved | undefined;
        const position = saved?.position ?? node.position;
        const quaternion = saved?.quaternion ?? node.quaternion;
        const row = known.get(poseKey(position.toArray(), quaternion.toArray()));
        const owner = row && owners.get(row.sensor);
        const motion = owner && motions.get(owner.scan.id);
        if (motion) {
          if (!saved)
            node.userData.placeBase = {
              position: node.position.clone(),
              quaternion: node.quaternion.clone(),
            } satisfies Saved;
          display(motion, now, shown);
          const moved = row.current && (motion.since === null || row.version > motion.since);
          offset.copy(moved ? motion.to : motion.from).invert();
          base.compose(position, quaternion, scratch.set(1, 1, 1));
          offset.premultiply(shown).multiply(base);
          offset.decompose(node.position, node.quaternion, scratch);
        } else if (saved) {
          node.position.copy(saved.position);
          node.quaternion.copy(saved.quaternion);
          delete node.userData.placeBase;
        }
        const light = owner?.scene.placement === "approximate";
        let styled = false;
        node.traverse((part) => {
          if (!(part instanceof T.Mesh) || Array.isArray(part.material)) return;
          styled = fade(part.material as T.Material, light) || styled;
        });
        // Counted where it is on screen: Real and Shape each draw the scan.
        if (styled && onScreen(root)) faint++;
      }
    return faint;
  }

  const layer: Layer = {
    group,
    frame() {
      const now = performance.now();
      let moving = 0;
      for (const [id, motion] of motions) {
        if (now > motion.until) motions.delete(id);
        else if (now < motion.began + motion.duration) moving++;
      }
      const faint = restyle(now);
      const at = canvas.parentElement?.dataset.at;
      const live = at === undefined || at === "now";
      const wanted = new Set<string>();
      for (const scene of list) {
        if (scene.main) continue;
        const pose = anchorPose(scene, now);
        if (!pose) continue;
        wanted.add(scene.sceneGroup);
        const item = ring(scene);
        const g = groundAt(pose);
        item.node.position.set(g.x, floor() + 0.006, g.z);
        item.node.visible = live;
        const edge = item.node.getObjectByName("edge") as T.Mesh<
          T.BufferGeometry,
          T.MeshBasicMaterial
        >;
        edge.material.opacity = scene.sceneGroup === selected ? 0.95 : 0.55;
      }
      for (const [key, item] of rings)
        if (!wanted.has(key)) {
          dispose(item.node);
          rings.delete(key);
        }
      const host = canvas.parentElement;
      if (host) {
        host.dataset.placeFaint = String(faint);
        host.dataset.placeRings = String(wanted.size);
        host.dataset.placeMoving = String(moving);
      }
      const next = handles(now);
      const key = JSON.stringify(next);
      if (key !== last) {
        last = key;
        watchers.forEach((watch) => watch(next));
      }
      if (moving) invalidate();
    },
    dispose() {
      motions.clear();
      restyle(performance.now());
      rings.forEach((item) => dispose(item.node));
      rings.clear();
      watchers.clear();
    },
  };
  return {
    ...layer,
    group,
    scenes(next: PlaceScene[]) {
      list = next;
      invalidate();
    },
    select(next: string | null) {
      selected = next;
      invalidate();
    },
    /** The selected scene's anchor ground pose, as drawn now. */
    ground(sceneGroup: string) {
      const scene = list.find((s) => s.sceneGroup === sceneGroup);
      const pose = scene && anchorPose(scene);
      return pose ? groundAt(pose) : null;
    },
    /** Show a scene at a hand pose while it is dragged, or (null) where it is. */
    preview(sceneGroup: string, target: Ground | null) {
      const scene = list.find((s) => s.sceneGroup === sceneGroup);
      const anchor = scene && anchorScan(scene.scans);
      if (!scene || !anchor) return;
      const move = target && moveTo(anchor.pose, target);
      for (const scan of scene.scans) {
        if (!move) {
          motions.delete(scan.id);
          continue;
        }
        const pose = matrixOf(scan.pose);
        const at = pose.clone().premultiply(move);
        motions.set(scan.id, {
          from: pose,
          to: pose,
          start: at,
          end: at,
          began: 0,
          duration: 0,
          until: Infinity,
          since: null,
        });
      }
      invalidate();
    },
    /**
     * Slide each scan from where it is drawn to its new pose. A scan held at a hand pose
     * goes on from there, so a Done never jumps back before it lands.
     */
    slide(moves: Move[], replied = false) {
      // A reply comes before its rows: what is drawn now still shows the old poses.
      const since = replied ? state.store.getState().version : null;
      const host = canvas.parentElement;
      if (host) host.dataset.placeSlides = String(Number(host.dataset.placeSlides ?? 0) + 1);
      const now = performance.now();
      const duration = reducedMotion() ? 0 : SLIDE_MS;
      for (const m of moves) {
        const held = motions.get(m.scanId);
        const from = matrixOf(m.from.pose);
        motions.set(m.scanId, {
          from,
          to: matrixOf(m.to.pose),
          start: held ? display(held, now) : from,
          end: matrixOf(m.to.pose),
          began: now,
          duration,
          until: now + duration + HOLD_MS,
          since,
        });
      }
      invalidate();
    },
    /** The ground point under a pointer, at floor height. */
    hit(clientX: number, clientY: number) {
      const rect = canvas.getBoundingClientRect();
      const ndc = new T.Vector2(
        ((clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
        -((clientY - rect.top) / Math.max(1, rect.height)) * 2 + 1,
      );
      const ray = new T.Raycaster();
      ray.setFromCamera(ndc, camera);
      const out = ray.ray.intersectPlane(new T.Plane(new T.Vector3(0, 1, 0), -floor()), scratch);
      return out ? { x: out.x, z: out.z } : null;
    },
    watch(update: (handles: Handles | null) => void) {
      watchers.add(update);
      update(handles(performance.now()));
      return () => {
        watchers.delete(update);
      };
    },
  };
}
export type PlaceOverlay = ReturnType<typeof placeOverlay>;
