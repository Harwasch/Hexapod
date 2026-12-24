import * as T from "three";
import type { Packet } from "@twin/live";
import { display, upright, type Rotation } from "../orientation";
import type { Context } from "./layer";

/**
 * Waking feedback: the seconds between a phone joining the room and the first
 * committed photo or mesh. The view marks the phone's live pose with a soft
 * shimmer, then shows a faint, low-resolution colour billboard of its preview
 * video in front of it, and fades both once real reconstruction arrives.
 */
export type Phase = "idle" | "joined" | "pose" | "coarse" | "settled";

/**
 * How much new reconstruction replaces the hint: eight mesh chunks, or one
 * photo projection (the stage weighs a photo item as eight). The colour hint
 * thins as this fills, and the phone settles once it is full.
 */
export const SETTLE_ITEMS = 8;

/** Give up waiting after this long, so a phone that never builds stops shimmering. */
export const WAKING_MAX_MS = 60_000;

/**
 * One sensor's waking state. `content` is how many reconstruction items the view
 * draws; the phone settles once that count grows past what it was when the
 * phone woke, so a rescan of a built scene still shows its waking period.
 */
export function wakeMachine() {
  let phase: Phase = "idle";
  let since = 0;
  let baseline = 0;
  let colour = false;
  let posed = false;
  function wake(now: number, content: number) {
    if (phase !== "idle") return;
    phase = "joined";
    since = now;
    baseline = content;
  }
  return {
    get phase() {
      return phase;
    },
    /** Whether a live pose arrived since waking, so the marker has somewhere to stand. */
    get posed() {
      return posed;
    },
    get since() {
      return since;
    },
    join(now: number, content: number) {
      wake(now, content);
    },
    /** Poses from a phone that never joined (a stored calibration) do not wake it. */
    pose() {
      if (phase !== "joined") return;
      posed = true;
      phase = colour ? "coarse" : "pose";
    },
    /** A preview frame decoded. Colour needs a pose to stand on, so it waits for one. */
    coarse() {
      colour = true;
      if (phase === "pose") phase = "coarse";
    },
    content(now: number, count: number) {
      if (phase === "idle" || phase === "settled") return;
      if (count >= baseline + SETTLE_ITEMS || now - since > WAKING_MAX_MS) phase = "settled";
    },
    /** 0 before any new reconstruction, 1 once it is enough to settle. */
    progress(count: number) {
      if (phase === "idle") return 0;
      return Math.min(1, Math.max(0, (count - baseline) / SETTLE_ITEMS));
    },
    leave() {
      phase = "idle";
      colour = false;
      posed = false;
    },
  };
}

const RANK: Record<Phase, number> = { idle: 0, settled: 0, joined: 1, pose: 2, coarse: 3 };
/** The most awake phase among sensors still waking, for the `data-waking` attribute. */
export function overall(phases: Iterable<Phase>): Phase | null {
  let best: Phase | null = null;
  for (const phase of phases) best = louder(best, phase);
  return best;
}
function louder(best: Phase | null, phase: Phase): Phase | null {
  return RANK[phase] > (best ? RANK[best] : 0) ? phase : best;
}

// The live frustum's lens (cameras.ts): half extents at unit depth.
const HALF_W = 0.36 / 0.51;
const HALF_H = 0.203 / 0.51;
/** Distance of the colour billboard in front of the phone, in metres. */
const BILLBOARD = 1.15;
const SAMPLE_MS = 250;
const PULSE_MS = 1600;
const SHIMMER_MS = 40;
const FADE_MS = 900;
const COARSE_W = 48;
const COARSE_H = 27;
const WHITE = new T.Color(0xffffff);
const tint = new T.Color();

/** A soft round spot: `inner` at the centre, held to `hold` of the radius, clear at the edge. */
function radial(size: number, inner: string, hold = 0) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d");
  if (g) {
    const r = size / 2;
    const fill = g.createRadialGradient(r, r, 0, r, r, r);
    fill.addColorStop(0, inner);
    if (hold) fill.addColorStop(hold, inner);
    fill.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = fill;
    g.fillRect(0, 0, size, size);
  }
  return canvas;
}

function shellGeometry() {
  const corners = [
    -HALF_W,
    HALF_H,
    -1,
    HALF_W,
    HALF_H,
    -1,
    HALF_W,
    -HALF_H,
    -1,
    -HALF_W,
    -HALF_H,
    -1,
  ];
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute([0, 0, 0, ...corners], 3));
  geometry.setIndex([0, 1, 0, 2, 0, 3, 0, 4, 1, 2, 2, 3, 3, 4, 4, 1]);
  return geometry;
}

export function waking(context: Pick<Context, "invalidate">, content: () => number) {
  const { invalidate } = context;
  const group = new T.Group();
  group.name = "waking";
  const shell = shellGeometry();
  const plane = new T.PlaneGeometry(1, 1);
  const glow = new T.CanvasTexture(radial(64, "rgba(255,255,255,0.9)"));
  const reduced =
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

  function sensor() {
    const tint = new T.Color(0xffffff);
    const root = new T.Group();
    const ripples = [0, 1].map(() => {
      const line = new T.LineSegments(
        shell,
        new T.LineBasicMaterial({
          color: tint,
          transparent: true,
          opacity: 0,
          depthTest: false,
          depthWrite: false,
          blending: T.AdditiveBlending,
        }),
      );
      line.scale.setScalar(0.51);
      line.renderOrder = 7;
      root.add(line);
      return line;
    });
    const halo = new T.Sprite(
      new T.SpriteMaterial({
        map: glow,
        color: tint,
        transparent: true,
        opacity: 0,
        depthTest: false,
        depthWrite: false,
        blending: T.AdditiveBlending,
      }),
    );
    halo.scale.setScalar(0.6);
    halo.renderOrder = 7;
    // Coarse colour: the preview video, drawn small and soft-edged, so it reads
    // as a hint of the room rather than a photo.
    const canvas = document.createElement("canvas");
    canvas.width = COARSE_W;
    canvas.height = COARSE_H;
    const paint = canvas.getContext("2d");
    const texture = new T.CanvasTexture(canvas);
    texture.colorSpace = T.SRGBColorSpace;
    texture.minFilter = T.LinearFilter;
    texture.generateMipmaps = false;
    const board = new T.Mesh(
      plane,
      new T.MeshBasicMaterial({
        map: texture,
        transparent: true,
        opacity: 0,
        side: T.DoubleSide,
        depthTest: false,
        depthWrite: false,
      }),
    );
    board.position.z = -BILLBOARD;
    board.renderOrder = 4;
    board.visible = false;
    root.add(halo, board);
    root.visible = false;
    group.add(root);
    return {
      machine: wakeMachine(),
      color: -1,
      root,
      ripples,
      halo,
      board,
      canvas,
      paint,
      texture,
      rotation: 0 as Rotation,
      video: undefined as HTMLVideoElement | undefined,
      sampled: 0,
      coarseAt: null as number | null,
      settledAt: null as number | null,
      dispose() {
        group.remove(root);
        ripples.forEach((line) => line.material.dispose());
        halo.material.dispose();
        board.material.dispose();
        texture.dispose();
      },
    };
  }
  type Item = ReturnType<typeof sensor>;
  const items = new Map<string, Item>();
  function item(id: string, color?: number) {
    let s = items.get(id);
    if (!s) {
      s = sensor();
      s.root.name = "waking:" + id;
      items.set(id, s);
    }
    if (color !== undefined && color !== s.color) {
      s.color = color;
      tint.set(color).lerp(WHITE, 0.35);
      for (const line of s.ripples) line.material.color.copy(tint);
      s.halo.material.color.copy(tint);
    }
    return s;
  }

  /** Draw the latest preview frame into the tiny canvas, fading its edges. */
  function sample(s: Item, now: number) {
    const v = s.video;
    if (!v || !s.paint || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return false;
    if (now - s.sampled < SAMPLE_MS) return true;
    s.sampled = now;
    const portrait = v.videoHeight > v.videoWidth;
    const w = portrait ? COARSE_H : COARSE_W;
    const h = portrait ? COARSE_W : COARSE_H;
    if (s.canvas.width !== w) {
      // A new size needs a new GPU texture; this happens at most on a turn.
      s.canvas.width = w;
      s.canvas.height = h;
      s.texture.dispose();
    }
    const g = s.paint;
    g.globalCompositeOperation = "copy";
    g.drawImage(v, 0, 0, w, h);
    g.globalCompositeOperation = "destination-in";
    g.drawImage(vignette, 0, 0, w, h);
    s.texture.needsUpdate = true;
    // The browser shows the video upright. Turn it back into the sensor's
    // landscape frame, which is the frame the pose describes.
    const turn = s.rotation - display(s.rotation, v.videoWidth, v.videoHeight);
    const quarter = turn === 90 || turn === 270;
    s.board.rotation.z = (turn * Math.PI) / 180;
    s.board.scale.set(
      2 * BILLBOARD * (quarter ? HALF_H : HALF_W),
      2 * BILLBOARD * (quarter ? HALF_W : HALF_H),
      1,
    );
    return true;
  }
  const vignette = radial(64, "rgba(255,255,255,1)", 0.5);
  let last: Phase | null = null;
  // The shimmer is slow and soft: about 25 draws a second is plenty, and leaves
  // the rest of the frame budget (and software GL in CI) to everything else.
  let tick: ReturnType<typeof setTimeout> | undefined;
  const next = () => {
    tick = undefined;
    invalidate();
  };

  return {
    group,
    /** A phone entered the room: the earliest signal, before any pose. */
    join(id: string, now = performance.now()) {
      item(id).machine.join(now, content());
      invalidate();
    },
    packet(id: string, p: Packet, color: number) {
      if (p.kind !== "pose") return;
      const s = items.get(id);
      if (!s) return;
      item(id, color);
      s.machine.pose();
      s.root.position.fromArray(p.values);
      s.root.quaternion.fromArray(p.values, 3).normalize();
      if (s.machine.phase !== "settled") s.rotation = upright(p.values, s.rotation);
    },
    video(id: string, v: HTMLVideoElement) {
      item(id).video = v;
    },
    leave(id: string) {
      const s = items.get(id);
      if (!s) return;
      s.dispose();
      items.delete(id);
    },
    /** Advance every sensor and draw its marker. Returns the overall phase. */
    frame(now = performance.now()) {
      const still = reduced?.matches ?? false;
      const count = content();
      let animating = false;
      let phase: Phase | null = null;
      for (const s of items.values()) {
        const { machine } = s;
        if (machine.phase !== "idle" && machine.phase !== "settled" && sample(s, now)) {
          machine.coarse();
        }
        machine.content(now, count);
        const current = machine.phase;
        phase = louder(phase, current);
        if (current === "coarse" && s.coarseAt === null) s.coarseAt = now;
        if (current === "settled" && s.settledAt === null) s.settledAt = now;
        // How much of the waking marker is left: 1 while waking, to 0 on settling.
        let left = machine.posed ? 1 : 0;
        if (s.settledAt !== null) left = still ? 0 : Math.max(0, 1 - (now - s.settledAt) / FADE_MS);
        if (current === "idle") left = 0;
        s.root.visible = machine.posed && left > 0;
        if (!s.root.visible) continue;
        const t = still ? 0.35 : ((now - machine.since) % PULSE_MS) / PULSE_MS;
        for (let i = 0; i < s.ripples.length; i++) {
          // Two outlines ripple outward from the lens, half a beat apart.
          const line = s.ripples[i];
          if (!line) continue;
          const r = still ? 0.35 : (t + i / 2) % 1;
          line.scale.setScalar(0.51 * (1 + 0.55 * r));
          line.material.opacity = left * 0.8 * (1 - r) * (still && i ? 0 : 1);
        }
        const beat = still
          ? 0.5
          : 0.5 + 0.5 * Math.sin((2 * Math.PI * (now - machine.since)) / PULSE_MS);
        s.halo.material.opacity = left * (0.35 + 0.35 * beat);
        s.board.visible = s.coarseAt !== null;
        if (s.coarseAt !== null) {
          const rise = still ? 1 : Math.min(1, (now - s.coarseAt) / 500);
          // The hint thins as real reconstruction takes its place.
          const room = 1 - 0.7 * machine.progress(count);
          s.board.material.opacity = 0.78 * rise * left * room;
        }
        animating ||= !still && left > 0;
      }
      group.userData.waking = phase;
      // Keep drawing only while something moves, then fall back to on-demand draws.
      if (phase !== last) invalidate();
      else if (animating) tick ??= setTimeout(next, SHIMMER_MS);
      last = phase;
      return phase;
    },
    dispose() {
      clearTimeout(tick);
      items.forEach((s) => s.dispose());
      items.clear();
      shell.dispose();
      plane.dispose();
      glow.dispose();
    },
  };
}
