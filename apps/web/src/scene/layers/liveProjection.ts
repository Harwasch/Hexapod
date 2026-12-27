import * as T from "three";
import type { Context } from "./layer";
import { calibrated, FADE_MS, freshness, lens, LIVE_SLOTS, select, STALE_MS } from "./liveLens";
import { projected, type Slot } from "./projected";

/** One depth map per selected camera. No readback or copies of the video. */
function projector(video: HTMLVideoElement, cal: Parameters<typeof lens>[0]) {
  const map = new T.VideoTexture(video);
  map.flipY = false;
  map.needsUpdate = true;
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
    expires: 0,
    updated: Date.now(),
    withdrawing: false,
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

export function liveProjection({ renderer, cutaway, invalidate, cameraSource }: Context) {
  const group = new T.Scene();
  const feeds = new Map<string, Feed>();
  const active = new Map<string, ReturnType<typeof projector>>();
  const proxies = new Map<T.Object3D, T.Mesh>();
  let skin: ReturnType<typeof projected> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let revision = 0;
  let enabled = true;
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

  function video(id: string, v?: HTMLVideoElement) {
    const old = feeds.get(id);
    if (old?.callback !== undefined) old.video.cancelVideoFrameCallback(old.callback);
    feeds.delete(id);
    if (active.has(id)) invalidate();
    if (!v || !cameraSource) return;
    const feed: Feed = { video: v };
    feeds.set(id, feed);
    function present() {
      feed.presented = Date.now();
      if (
        enabled &&
        (active.has(id) ||
          (active.size < LIVE_SLOTS && calibrated(cameraSource?.(id)?.calibration)))
      )
        invalidate();
      feed.callback = feed.video.requestVideoFrameCallback(present);
    }
    if (typeof v.requestVideoFrameCallback === "function")
      feed.callback = v.requestVideoFrameCallback(present);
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

  function project(surface?: T.Group) {
    enabled = !!surface;
    if (!feeds.size && !active.size) return;
    clearTimeout(timer);
    const now = Date.now();
    const ready = new Map<
      string,
      { feed: Feed; cal: Parameters<typeof lens>[0]; expires: number }
    >();
    if (surface)
      for (const [id, feed] of feeds) {
        const s = cameraSource?.(id);
        const presented = feed.callback === undefined ? s?.lastDecoded : feed.presented;
        if (
          !calibrated(s?.calibration) ||
          s.lastFrame === undefined ||
          presented === undefined ||
          !freshness(now, s.lastFrame, presented) ||
          feed.video.readyState < 2 ||
          !feed.video.videoWidth ||
          !feed.video.videoHeight
        )
          continue;
        ready.set(id, {
          feed,
          cal: s.calibration,
          expires: Math.min(s.lastFrame, presented) + STALE_MS,
        });
      }
    const slots: Slot[] = [];
    let next = Infinity;
    for (const [id, p] of active) {
      const input = ready.get(id);
      const v = input?.feed.video;
      if (
        !surface ||
        (now >= p.expires && !input) ||
        (input &&
          (input.cal.version !== p.version ||
            v !== p.map.image ||
            v?.videoWidth !== p.pixels ||
            v.videoHeight !== p.height))
      ) {
        p.dispose();
        active.delete(id);
      }
    }
    // A withdrawing feed holds its slot through the short fade.
    for (const id of select(active.keys(), ready.keys())) {
      const input = ready.get(id);
      let p = active.get(id);
      if (!p && input) {
        p = projector(input.feed.video, input.cal);
        active.set(id, p);
      }
      if (!p) continue;
      if (input) p.expires = input.expires;
      const dt = !input && !p.withdrawing ? 0 : Math.max(0, now - p.updated);
      p.withdrawing = !input;
      p.updated = now;
      p.opacity = Math.min(
        (p.expires - now) / FADE_MS,
        T.MathUtils.clamp(p.opacity + (input ? dt : -dt) / FADE_MS, 0, 1),
      );
      if (!input && p.opacity <= 0) {
        p.dispose();
        active.delete(id);
        invalidate();
        continue;
      }
      slots.push(p);
      next = Math.min(next, !input || p.opacity < 1 ? now : p.expires - FADE_MS);
    }
    if (next <= now) invalidate();
    else if (next < Infinity) timer = setTimeout(invalidate, next - now);
    if (!surface || !slots.length) {
      group.clear();
      proxies.clear();
      skin?.bind([]);
      return;
    }
    skin ??= projected(cutaway, 0, true);
    sync(surface, skin.material);
    for (const p of active.values()) if (p.revision !== revision) prepass(p);
    skin.bind(slots);
  }
  return {
    group,
    video,
    project,
    dispose() {
      clearTimeout(timer);
      renderer.domElement.removeEventListener("webglcontextrestored", restored);
      for (const id of feeds.keys()) video(id);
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
