import type { Group, PerspectiveCamera, Vector3, WebGLRenderer } from "three";
import type { Packet } from "@twin/live";
import type { memory } from "../store";
import type { Chunk, LodManifest } from "../lod";
import type { Source } from "./liveLens";
import type { Cutaway } from "../cutaway";
import type { Look } from "./occupancy";
import type { ReadRange } from "../blocks/blocks";
import type { Models } from "./models";
export interface Context {
  camera: PerspectiveCamera;
  cameraSource?: (id: string) => Source | undefined;
  renderer: WebGLRenderer;
  state: ReturnType<typeof memory>;
  invalidate: () => void;
  /** `max` requests a downscaled keyframe photo (see LodManifest.photoMax). */
  preview: (version: number, signal: AbortSignal, max?: number) => Promise<ArrayBuffer>;
  /** One mesh chunk's bytes, read in bundles. Absent where there is no server for it. */
  chunk?: (version: number, signal: AbortSignal) => Promise<ArrayBuffer>;
  /** Built models already on the GPU, shared by the live view and the past. */
  models?: Models;
  /** Coarse-first levels, or null when the server has none. */
  lod?: Promise<LodManifest | null>;
  /** Scene-relative binary read, for LOD levels. */
  bytes?: (path: string, signal: AbortSignal) => Promise<ArrayBuffer>;
  /** The same for part of a file. Fails where the server would send all of it. */
  range?: ReadRange;
  /**
   * Epoch ms by which the coarse level must have arrived, shared with the
   * manifest request so the whole coarse-first attempt falls back to
   * per-chunk previews within LOD_FALLBACK_MS of opening the room.
   */
  lodDeadline?: number;
  cutaway?: Cutaway;
  /**
   * GPU memory budget for the whole view. Layers that stream detail should stop adding (and
   * may drop their finest level) while `over()` is true. Measured when the view rests.
   */
  gpu?: { over: () => boolean; used: () => number; cap: number };

  read: <T>(path: string, body?: object) => Promise<T>;
}
export type Triangle = readonly [Vector3, Vector3, Vector3];

export interface Layer {
  group: Group;
  previewMesh?: (id: string, p: Chunk) => void;
  packet?: (id: string, p: Packet, color: number) => void;
  video?: (id: string, video?: HTMLVideoElement) => void;
  project?: (surface?: Group, refreshOnly?: boolean) => void;
  frame?: (ms: number) => void;
  /** One look of a phone that is scanning now, its picture included. */
  look?: (look: Look, picture: ImageBitmap) => void;
  leave?: (id: string) => void;
  /** Whether saved data already shows this triangle, for what `sensor` saw at revision `head`. */
  shows?: (triangle: Triangle, sensor: string, head: number) => boolean;
  /** Changes whenever `shows` may answer differently. */
  shown?: () => number;
  dispose?: () => void | Promise<void>;
}
export type Factory = (context: Context) => Layer;
