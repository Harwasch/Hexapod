import * as T from "three";
import type { Packet } from "@twin/live";
import { display, type Rotation } from "../orientation";
import type { Element } from "../store";
import type { Context } from "./layer";

/**
 * Waking feedback: the seconds between a phone joining the room and the first
 * committed photo or mesh. The view marks the phone's live pose with a soft
 * shimmer, then shows a faint, low-resolution colour billboard of its preview
 * video in front of it, and fades both once real reconstruction arrives.
 */
export type Phase = "joined" | "pose" | "coarse" | "settled";

// iOS PreviewAdmission sends at most ten mesh batches/s. Eight distinct batches
// give roughly 0.8 s of coverage at full rate. One colour projection suffices.
export const SETTLE_ITEMS = 8;
const PULSE_MS = 1600;
// A rescan already has context. Allow two pulses to acknowledge the phone.
export const RESCAN_MS = 2 * PULSE_MS;
export const WAKING_MAX_MS = 60_000;

interface Head {
  version: number;
  elements: Element[];
}

function reconstruction(e: Element) {
  return (
    !e.supersededAt &&
    ((e.layer === "mesh" && e.class === "chunk") ||
      (e.layer === "photo" && (e.class === "keyframe" || e.class === "spz")) ||
      (e.layer === "tiles" && !!e.parts?.length))
  );
}

/** Only this phone's live batches and commits newer than its join count.
 * Renderer child counts also change on LOD swaps, delayed loads and seeks. */
export function wakeMachine(id: string, since: number, head: Head, liveMesh = false) {
  const deadline =
    since + (liveMesh || head.elements.some(reconstruction) ? RESCAN_MS : WAKING_MAX_MS);
  let version = head.version;
  const chunks = new Set<number>();
  const mesh = "mesh:" + id + ":";
  const keyframe = "kf:" + id + ":";
  const fromPhone = (ref: string) => ref === id || ref.startsWith(keyframe);
  let phase: Phase = "joined";
  function chunk(anchor: number) {
    if (chunks.size < SETTLE_ITEMS) chunks.add(anchor);
  }
  return {
    since,
    deadline,
    get phase() {
      return phase;
    },
    get progress() {
      return chunks.size / SETTLE_ITEMS;
    },
    pose() {
      if (phase === "joined") phase = "pose";
    },
    coarse(available = true) {
      if (phase === "pose" || phase === "coarse") phase = available ? "coarse" : "pose";
    },
    chunk,
    content(now: number, next: Head) {
      if (phase === "settled") return;
      if (next.version > version) {
        for (const row of next.elements) {
          if (row.version <= version || !reconstruction(row)) continue;
          if (row.layer === "mesh") {
            if (row.id.startsWith(mesh)) chunk(Number(row.id.slice(mesh.length)));
          } else if (
            // Baseline tiles are scene-wide. Photo tiles carry keyframe references.
            row.layer === "tiles" ||
            row.id.startsWith(keyframe) ||
            row.evidenceRefs.some(fromPhone)
          ) {
            phase = "settled";
            break;
          }
        }
        version = next.version;
      }
      if (chunks.size >= SETTLE_ITEMS || now >= deadline) phase = "settled";
    },
  };
}

const RANK: Record<Phase, number> = { settled: 0, joined: 1, pose: 2, coarse: 3 };
function louder(best: Phase | null, phase: Phase): Phase | null {
  return RANK[phase] > (best ? RANK[best] : 0) ? phase : best;
}

// The live frustum's lens (cameras.ts): half extents at unit depth.
const HALF_W = 0.36 / 0.51;
const HALF_H = 0.203 / 0.51;
/** Distance of the colour billboard in front of the phone, in metres. */
const BILLBOARD = 1.15;
const SAMPLE_MS = 250;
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

export function waking(context: Pick<Context, "invalidate" | "state">, liveMesh: () => boolean) {
  const { invalidate, state } = context;
  const group = new T.Group();
  group.name = "waking";
  const shell = shellGeometry();
  const plane = new T.PlaneGeometry(1, 1);
  const glow = new T.CanvasTexture(radial(64, "rgba(255,255,255,0.9)"));
  const reduced =
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

  function sensor(id: string, now: number, confirmed: boolean) {
    const root = new T.Group();
    root.name = "waking:" + id;
    const ripples = [0, 1].map(() => {
      const line = new T.LineSegments(
        shell,
        new T.LineBasicMaterial({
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
    board.material.forceSinglePass = true;
    board.position.z = -BILLBOARD;
    board.renderOrder = 4;
    board.visible = false;
    root.add(halo, board);
    root.visible = false;
    group.add(root);
    return {
      id,
      confirmed,
      machine: wakeMachine(id, now, state.store.getState(), liveMesh()),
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
      sampled: -Infinity,
      nextPulse: 0,
      coarseAt: null as number | null,
      settledAt: null as number | null,
      dispose() {
        this.video?.removeEventListener("loadeddata", invalidate);
        this.video = undefined;
        root.visible = false;
        group.remove(root);
        ripples.forEach((line) => line.material.dispose());
        halo.material.dispose();
        board.material.dispose();
        texture.dispose();
        canvas.width = canvas.height = 0;
      },
    };
  }
  type Item = ReturnType<typeof sensor>;
  const items: Item[] = [];
  function find(id: string) {
    for (const s of items) if (s.id === id) return s;
  }

  /** Keep the downsample and mask on canvas. No CPU pixel readback or mipmaps. */
  function sample(s: Item, now: number) {
    const v = s.video;
    if (now - s.sampled < SAMPLE_MS) return false;
    if (!v || !s.paint || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return false;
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
  let closed = false;
  let tick: ReturnType<typeof setTimeout> | undefined;
  let due = Infinity;
  function cancel() {
    clearTimeout(tick);
    tick = undefined;
    due = Infinity;
  }
  function next() {
    tick = undefined;
    due = Infinity;
    invalidate();
  }
  function remove(index: number) {
    const s = items[index];
    if (!s) return;
    s.dispose();
    items.splice(index, 1);
    if (!items.length) cancel();
  }

  return {
    group,
    join(id: string, now = performance.now(), confirmed = true) {
      if (closed) return;
      const previous = find(id);
      if (previous) {
        previous.confirmed ||= confirmed;
      } else {
        items.push(sensor(id, now, confirmed));
      }
      invalidate();
    },
    packet(id: string, p: Packet, color: number, rotation: Rotation = 0) {
      const s = find(id);
      if (!s) return;
      if ((p.kind === "add" || p.kind === "update") && p.indices.length) s.machine.chunk(p.anchor);
      if (p.kind !== "pose") return;
      if (color !== s.color) {
        s.color = color;
        tint.set(color).lerp(WHITE, 0.35);
        for (const line of s.ripples) line.material.color.copy(tint);
        s.halo.material.color.copy(tint);
      }
      s.machine.pose();
      s.root.position.fromArray(p.values);
      s.root.quaternion.fromArray(p.values, 3).normalize();
      s.rotation = rotation;
    },
    video(id: string, v?: HTMLVideoElement) {
      const s = find(id);
      if (!s || s.video === v || (v && s.machine.phase === "settled")) return;
      s.video?.removeEventListener("loadeddata", invalidate);
      s.video = v;
      s.sampled = -Infinity;
      s.machine.coarse(false);
      s.coarseAt = null;
      s.board.visible = false;
      v?.addEventListener("loadeddata", invalidate, { once: true });
      invalidate();
    },
    leave(id: string) {
      const index = items.findIndex((s) => s.id === id);
      if (index >= 0) remove(index);
    },
    frame(now = performance.now()) {
      const still = reduced?.matches ?? false;
      let phase: Phase | null = null;
      let redraw = Infinity;
      for (let i = items.length - 1; i >= 0; i--) {
        const s = items[i];
        if (!s) continue;
        const { machine } = s;
        if (!s.confirmed) continue;
        // A pose and its first commit can arrive between the same two draws.
        // Give that pose one draw before starting its fade.
        const firstPose = group.visible && !s.root.visible && machine.phase === "pose";
        if (!firstPose || now >= machine.deadline || still)
          machine.content(now, state.store.getState());
        if (machine.phase === "settled") {
          s.settledAt ??= Math.min(now, machine.deadline);
          if (!group.visible || !s.root.visible || still || now - s.settledAt >= FADE_MS) {
            remove(i);
            continue;
          }
        }
        if (!group.visible) continue;
        if (machine.phase !== "settled") {
          redraw = Math.min(redraw, machine.deadline);
          if (machine.phase !== "joined" && (!still || s.coarseAt === null) && sample(s, now)) {
            machine.coarse();
            s.coarseAt ??= now;
          }
        }
        phase = louder(phase, machine.phase);
        if (machine.phase === "joined") continue;
        s.root.visible = true;
        // Poses and other layers can redraw faster than the shimmer.
        if (!still) {
          if (now < s.nextPulse) {
            redraw = Math.min(redraw, s.nextPulse);
            continue;
          }
          s.nextPulse = now + SHIMMER_MS;
          redraw = Math.min(redraw, s.nextPulse);
        }
        const left = s.settledAt === null ? 1 : 1 - (now - s.settledAt) / FADE_MS;
        const t = still ? 0.35 : ((now - machine.since) % PULSE_MS) / PULSE_MS;
        for (let j = 0; j < s.ripples.length; j++) {
          const line = s.ripples[j];
          if (!line) continue;
          const r = still ? 0.35 : (t + j / 2) % 1;
          line.scale.setScalar(0.51 * (1 + 0.55 * r));
          line.material.opacity = left * 0.8 * (1 - r) * (still && j ? 0 : 1);
        }
        const beat = still
          ? 0.5
          : 0.5 + 0.5 * Math.sin((2 * Math.PI * (now - machine.since)) / PULSE_MS);
        s.halo.material.opacity = left * (0.35 + 0.35 * beat);
        s.board.visible = s.coarseAt !== null;
        if (s.coarseAt !== null) {
          const rise = still ? 1 : Math.min(1, ((s.settledAt ?? now) - s.coarseAt) / 500);
          s.board.material.opacity = 0.78 * rise * left * (1 - 0.7 * machine.progress);
        }
      }
      // A quiet room still needs a single expiry draw, even under reduced motion.
      if (redraw !== due) {
        cancel();
        if (redraw !== Infinity) {
          due = redraw;
          tick = setTimeout(next, Math.max(0, due - now));
        }
      }
      return phase;
    },
    dispose() {
      if (closed) return;
      closed = true;
      cancel();
      for (const s of items) s.dispose();
      items.length = 0;
      shell.dispose();
      plane.dispose();
      glow.dispose();
    },
  };
}
