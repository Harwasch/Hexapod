import * as T from "three";
import { decode, type Packet } from "@twin/live";
import { appeared, type Element } from "../store";
import type { Context } from "./layer";
import type { MeshLayer, Skin } from "./mesh";
import type { BuildCoverage } from "./meshLod";
import { depthPatch } from "./patch";

// Reads in flight: chunks travel in bundles, photos' depth grids one by one.
const CHUNKS = 256;
const SINGLES = 6;
/** Time a frame may spend turning read bytes into surfaces, ms. */
const BUILD_MS = 10;
/** Surfaces playback will need this soon are read and built before their time comes. */
const AHEAD_MS = 10_000;
/** Rough bytes a surface piece holds beside its geometry (materials, photo scores). */
const OVERHEAD = 8192;

interface Piece {
  part: ReturnType<Skin["surface"]>;
  bytes: number;
  shown: boolean;
  /** Frame it was last on screen. */
  used: number;
}
interface Want {
  key: string;
  /** Epoch ms this revision appeared. */
  since: number;
  row?: Element;
  packet?: Extract<Packet, { kind: "add" | "update" }>;
}
export interface PastMesh extends MeshLayer {
  /** The room's own packets as of the instant now shown, replacing the previous set. */
  replay: (entries: { id: string; packet: Packet; color: number }[]) => void;
}

/**
 * Surfaces at a past instant. Unlike the live mesh, moving through time drops nothing: each
 * revision read stays built, off the scene, and showing it again costs one attach. Pieces no
 * instant has shown for longest go first once their memory passes the budget.
 *
 * It never shows a later surface at an earlier time. An earlier revision of the same piece may
 * stand in while its successor loads: that is what was there last.
 */
export function pastMesh(
  { state, preview, chunk, invalidate, camera, gpu }: Context,
  skin: Skin,
): PastMesh {
  const group = new T.Group();
  const pieces = new Map<string, Piece>();
  /** What stands for each piece id now. */
  const shown = new Map<string, { key: string; since: number }>();
  const reading = new Set<string>();
  const failed = new Set<string>();
  const arrived: { key: string; since: number; build: () => Piece | undefined }[] = [];
  const abort = new AbortController();
  const budget = Math.max(64 * 2 ** 20, (gpu?.cap ?? 2 ** 30) / 4);
  let packets = new Map<string, Want & { color: number }>();
  let held = 0;
  let tick = 0;
  let ahead: { from: number; source: unknown; rows: Element[] } | undefined;

  function built(geometry: T.BufferGeometry, color: number, pose?: number[]): Piece {
    const part = skin.surface(geometry, color, pose);
    if (geometry.hasAttribute("uv")) part.back("depth");
    part.show?.(false);
    let bytes = OVERHEAD + (geometry.index?.array.byteLength ?? 0);
    for (const a of Object.values(geometry.attributes)) bytes += a.array.byteLength;
    return { part, bytes, shown: false, used: tick };
  }
  function surface(p: Extract<Packet, { kind: "add" | "update" }>) {
    if (!p.values.every(Number.isFinite)) throw Error("Invalid mesh");
    const geometry = new T.BufferGeometry();
    geometry.setAttribute("position", new T.Float32BufferAttribute(p.values, 3));
    geometry.setIndex(p.indices);
    return geometry;
  }
  function keep(key: string, piece: Piece) {
    pieces.set(key, piece);
    held += piece.bytes;
  }
  function show(piece: Piece, on: boolean) {
    if (on) piece.used = tick;
    if (piece.shown === on) return;
    piece.shown = on;
    if (on) group.add(piece.part.node);
    else piece.part.node.removeFromParent();
    piece.part.show?.(on);
  }
  function trim() {
    if (held <= budget) return;
    const idle = [...pieces].filter(([, p]) => !p.shown).sort((a, b) => a[1].used - b[1].used);
    for (const [key, piece] of idle) {
      if (held <= budget) break;
      piece.part.dispose();
      pieces.delete(key);
      held -= piece.bytes;
    }
  }
  const keyOf = (e: Element) => e.id + "@" + String(e.version);
  const isChunk = (e: Element) => e.layer === "mesh" && e.class === "chunk";
  function read(e: Element) {
    const key = keyOf(e);
    reading.add(key);
    const photo = e.layer === "photo";
    void (photo || !chunk ? preview : chunk)(e.version, abort.signal)
      .then((data) =>
        arrived.push({
          key,
          since: appeared(e),
          build() {
            if (photo) return built(depthPatch(data).geometry, 0xb4c6d8, e.pose);
            const p = decode(new Uint8Array(data));
            if ((p.kind !== "add" && p.kind !== "update") || !p.indices.length) return undefined;
            return built(surface(p), p.color, e.pose);
          },
        }),
      )
      .catch(() => {
        // Gone or unreadable: nothing to draw, and nothing to wait for.
        failed.add(key);
        reading.delete(key);
      })
      .finally(() => {
        if (!abort.signal.aborted) invalidate();
      });
  }
  function build() {
    const until = performance.now() + BUILD_MS;
    while (arrived.length) {
      const next = arrived.shift();
      if (!next) break;
      reading.delete(next.key);
      try {
        const piece = next.build();
        if (piece) keep(next.key, piece);
        else failed.add(next.key);
      } catch {
        failed.add(next.key);
      }
      if (performance.now() > until) break;
    }
    if (arrived.length) invalidate();
  }
  const where = new T.Vector3();
  function request(rows: Element[], limit: number) {
    const queue = rows.filter((e) => {
      const key = keyOf(e);
      return !pieces.has(key) && !reading.has(key) && !failed.has(key);
    });
    const room = limit - reading.size;
    if (queue.length > room) {
      const distance = (e: Element) =>
        where.fromArray(e.pose).distanceToSquared(camera.position) || 0;
      queue.sort((a, b) => distance(a) - distance(b));
    }
    for (const e of queue.slice(0, Math.max(0, room))) read(e);
    return queue.length;
  }

  return {
    group,
    frame(ms, coverage?: BuildCoverage) {
      if (!group.visible) return group.children.length > 0;
      tick++;
      build();
      const rows = coverage?.live ?? state.at(ms).elements;
      const wanted = new Map<string, Want>();
      for (const e of rows)
        if (isChunk(e)) wanted.set(e.id, { key: keyOf(e), since: appeared(e), row: e });
      for (const [id, want] of packets) if (!coverage?.builtThrough(id)) wanted.set(id, want);
      if (!wanted.size) {
        // Nothing meshed yet: the photos' own depth.
        for (const e of rows)
          if (e.layer === "photo" && e.class === "keyframe")
            wanted.set(e.id, { key: keyOf(e), since: appeared(e), row: e });
      }
      const until = performance.now() + BUILD_MS;
      const next = new Map<string, { key: string; since: number }>();
      const missing: Element[] = [];
      for (const [id, want] of wanted) {
        let piece = pieces.get(want.key);
        if (!piece && want.packet && performance.now() < until) {
          const p = want.packet;
          piece = built(surface(p), p.color);
          keep(want.key, piece);
        }
        const before = shown.get(id);
        const standIn = before && before.since <= ms && pieces.has(before.key) ? before : undefined;
        // A piece still choosing its photos lets its predecessor stand a moment longer.
        if (piece && (!standIn || standIn.key === want.key || piece.part.ready?.() !== false))
          next.set(id, want);
        else {
          if (standIn) next.set(id, standIn);
          if (want.row && !piece) missing.push(want.row);
          else invalidate();
        }
      }
      // Show before hiding: a photo both use stays on the GPU.
      const stay = new Set<Piece>();
      for (const { key } of next.values()) {
        const piece = pieces.get(key);
        if (!piece) continue;
        stay.add(piece);
        show(piece, true);
      }
      for (const { key } of shown.values()) {
        const piece = pieces.get(key);
        if (piece && !stay.has(piece)) show(piece, false);
      }
      shown.clear();
      for (const [id, item] of next) shown.set(id, item);
      group.userData.missing = missing.length;

      const chunks = missing.filter(isChunk);
      if (!request(chunks, chunk ? CHUNKS : SINGLES) && chunks.length === missing.length) {
        const source = state.store.getState().review?.elements;
        let coming = ahead;
        if (
          !coming ||
          coming.source !== source ||
          ms < coming.from ||
          ms > coming.from + AHEAD_MS / 4
        )
          ahead = coming = {
            from: ms,
            source,
            rows: (source ?? []).filter((e) => {
              const at = appeared(e);
              return isChunk(e) && at > ms && at <= ms + 1.25 * AHEAD_MS;
            }),
          };
        request(coming.rows, chunk ? CHUNKS / 2 : SINGLES);
      } else
        request(
          missing.filter((e) => !isChunk(e)),
          SINGLES,
        );
      trim();
      return wanted.size > 0 || group.children.length > 0;
    },
    replay(entries) {
      packets = new Map();
      for (const { id, packet, color } of entries)
        if ((packet.kind === "add" || packet.kind === "update") && packet.indices.length) {
          const base = "mesh:" + id + ":" + String(packet.anchor);
          const key = base + "@room:" + String(packet.ms);
          packets.set(base, { key, since: packet.ms, packet, color });
        }
    },
    leave() {
      // The past does not change when a phone leaves.
    },
    dispose() {
      abort.abort();
      for (const piece of pieces.values()) piece.part.dispose();
      pieces.clear();
      shown.clear();
      arrived.length = 0;
      skin.dispose?.();
    },
  };
}
