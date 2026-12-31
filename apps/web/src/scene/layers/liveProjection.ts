import * as T from "three";
import type { Context } from "./layer";
import { calibrated, FADE_MS, freshness, lens, LIVE_SLOTS, select, STALE_MS } from "./liveLens";
import { projected, type Slot } from "./projected";

/** One depth map per selected camera. No readback or copies of the video. */
function projector(video: HTMLVideoElement, cal: Parameters<typeof lens>[0]) {
  // VideoTexture subscribes to the element itself. Drive uploads explicitly
  // from our single cancellable callback, borrowing the panel's video element.
  const map = new T.VideoFrameTexture();
  map.flipY = false;
  const long = 1024;
  const scale = long / Math.max(video.videoWidth, video.videoHeight);
  const w = Math.max(1, Math.round(video.videoWidth * scale));
  const h = Math.max(1, Math.round(video.videoHeight * scale));
  const depth = new T.DepthTexture(w, h);
  const target = new T.WebGLRenderTarget(w, h, { depthTexture: depth });
  return {
    ...lens(cal),
    version: cal.version,
    map,
    depth,
    target,
    pixels: video.videoWidth,
    height: video.videoHeight,
    turn: 0,
    sharp: 1,
    revision: -1,
    opacity: 0,
    since: Date.now(),
    uploaded: -1,
    dispose() {
      map.dispose();
      target.dispose();
    },
  };
}

interface Feed {
  video: HTMLVideoElement;
  callback?: number;
  presented?: number;
}

export function liveProjection({ renderer, cutaway, invalidate, cameraSource, gpu }: Context) {
  const group = new T.Scene();
  const feeds = new Map<string, Feed>();
  const active = new Map<string, ReturnType<typeof projector>>();
  const proxies = new Map<T.Object3D, T.Mesh>();
  let skin: ReturnType<typeof projected> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let revision = 0;
  let surface: T.Group | undefined;
  let disposed = false;
  // The scan is its own depth reference. Bias by one depth texel's slope
  // plus quantization, rather than the allowance for noisy LiDAR samples.
  const depthOnly = new T.MeshDepthMaterial({
    side: T.DoubleSide,
    colorWrite: false,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 2,
  });
  const restored = () => revision++;
  renderer.domElement.addEventListener("webglcontextrestored", restored);

  function stop(feed: Feed) {
    if (feed.callback !== undefined) feed.video.cancelVideoFrameCallback(feed.callback);
    feed.callback = feed.presented = undefined;
  }

  function video(id: string, v?: HTMLVideoElement) {
    if (disposed || !cameraSource) return;
    const old = feeds.get(id);
    if (old) stop(old);
    if (v) feeds.set(id, { video: v });
    else feeds.delete(id);
    project(surface, true);
  }

  function enabled() {
    return surface?.visible && group.visible && group.parent?.visible !== false && !gpu?.over();
  }

  function watch(id: string, feed: Feed) {
    if (feed.callback !== undefined) return;
    const handle = feed.video.requestVideoFrameCallback((now, metadata) => {
      if (feed.callback !== handle) return; // detached or cancelled while queued
      feed.callback = undefined;
      const s = cameraSource?.(id);
      if (!enabled() || !calibrated(s?.calibration)) {
        stop(feed);
        return;
      }
      const time = Date.now();
      feed.presented = time - Math.max(0, now - metadata.presentationTime);
      if (
        (active.has(id) || active.size < LIVE_SLOTS) &&
        freshness(time, s.lastFrame, feed.presented)
      )
        invalidate();
      watch(id, feed);
    });
    feed.callback = handle;
  }

  // Borrow the exact drawn triangles, including GLB tiles, after LOD swaps
  // and place transforms. Neither pass owns or disposes their geometry.
  function sync(surface: T.Group, material: T.ShaderMaterial) {
    const removed = new Set(proxies.keys());
    surface.updateWorldMatrix(true, true);
    surface.traverseVisible((node) => {
      if (!(node instanceof T.Mesh) || !node.userData.pick) return;
      removed.delete(node);
      let mesh = proxies.get(node);
      if (!mesh) {
        mesh = new T.Mesh(node.geometry, material);
        mesh.matrixAutoUpdate = false;
        mesh.onBeforeRender = () => {
          // Match the underlying level's depth bias, even during LOD overlap.
          const base = node.material as T.Material;
          material.polygonOffsetFactor = base.polygonOffsetFactor;
          material.polygonOffsetUnits = base.polygonOffsetUnits;
        };
        proxies.set(node, mesh);
        group.add(mesh);
        revision++;
      }
      if (!mesh.matrix.equals(node.matrixWorld)) {
        mesh.matrix.copy(node.matrixWorld);
        mesh.matrixWorldNeedsUpdate = true;
        revision++;
      }
    });
    for (const node of removed) {
      proxies.get(node)?.removeFromParent();
      proxies.delete(node);
      revision++;
    }
  }

  function prepass(p: ReturnType<typeof projector>) {
    const previous = renderer.getRenderTarget();
    try {
      group.overrideMaterial = depthOnly;
      renderer.setRenderTarget(p.target);
      renderer.render(group, p.camera);
      p.revision = revision;
    } finally {
      renderer.setRenderTarget(previous);
      group.overrideMaterial = null;
    }
  }

  // Roster changes may start or stop observation between draws. Only a
  // scene draw may upload a frame or issue the depth pass.
  function project(scan?: T.Group, refreshOnly = false) {
    if (disposed) return;
    surface = scan;
    if (!feeds.size && !active.size) return;
    const visible = enabled();
    const now = Date.now();
    const ready = new Map<
      string,
      {
        video: HTMLVideoElement;
        cal: Parameters<typeof lens>[0];
        presented: number;
        expires: number;
      }
    >();
    for (const [id, feed] of feeds) {
      const s = visible ? cameraSource?.(id) : undefined;
      if (!calibrated(s?.calibration)) {
        stop(feed);
        continue;
      }
      const v = feed.video;
      const canWatch = typeof v.requestVideoFrameCallback === "function";
      if (canWatch) watch(id, feed);
      const presented = canWatch ? feed.presented : s.lastDecoded;
      if (
        s.lastFrame === undefined ||
        presented === undefined ||
        !freshness(now, s.lastFrame, presented) ||
        v.readyState < 2 ||
        !v.videoWidth ||
        !v.videoHeight
      )
        continue;
      const { method, resolution } = s.calibration;
      if (
        method === "manual" &&
        resolution &&
        resolution[0] * v.videoHeight !== resolution[1] * v.videoWidth
      )
        continue;
      ready.set(id, {
        video: v,
        cal: s.calibration,
        presented,
        expires: Math.min(s.lastFrame, presented) + STALE_MS,
      });
    }
    const previous = active.size;
    for (const [id, p] of active) {
      const input = ready.get(id);
      if (
        input?.cal.version !== p.version ||
        input.video !== p.map.image ||
        input.video.videoWidth !== p.pixels ||
        input.video.videoHeight !== p.height
      ) {
        p.dispose();
        active.delete(id);
      }
    }
    const selected = select(active.keys(), ready.keys());
    if (refreshOnly && visible) {
      const removed = previous !== active.size;
      if (removed) skin?.bind([...active.values()]);
      if (removed || selected.some((id) => active.get(id)?.uploaded !== ready.get(id)?.presented))
        invalidate();
    }
    if (!active.size) {
      clearTimeout(timer);
      group.clear();
      proxies.clear();
      skin?.bind([]);
    }
    if (refreshOnly || !scan || !selected.length) return;
    clearTimeout(timer);
    const slots: Slot[] = [];
    let next = Infinity;
    for (const id of selected) {
      const input = ready.get(id);
      if (!input) continue;
      let p = active.get(id);
      if (!p) {
        p = projector(input.video, input.cal);
        active.set(id, p);
      }
      if (p.uploaded !== input.presented) {
        p.map.setFrame(input.video);
        p.uploaded = input.presented;
      }
      p.opacity = T.MathUtils.clamp(Math.min(now - p.since, input.expires - now) / FADE_MS, 0, 1);
      slots.push(p);
      next = Math.min(next, p.opacity < 1 ? now : input.expires - FADE_MS);
    }
    if (next <= now) invalidate();
    else if (next < Infinity) timer = setTimeout(invalidate, next - now);
    skin ??= projected(cutaway, 0, true);
    sync(scan, skin.material);
    for (const p of active.values()) if (p.revision !== revision) prepass(p);
    skin.bind(slots);
  }
  return {
    group,
    video,
    project,
    dispose() {
      if (disposed) return;
      disposed = true;
      surface = undefined;
      clearTimeout(timer);
      renderer.domElement.removeEventListener("webglcontextrestored", restored);
      for (const feed of feeds.values()) stop(feed);
      feeds.clear();
      skin?.bind([]);
      for (const p of active.values()) p.dispose();
      active.clear();
      group.removeFromParent();
      group.clear();
      proxies.clear();
      depthOnly.dispose();
      skin?.material.dispose();
    },
  };
}
