import type { Group, PerspectiveCamera, WebGLRenderer } from "three";
import type { Packet } from "@twin/live";
import type { memory } from "../store";
export interface Context {
  camera: PerspectiveCamera;
  renderer: WebGLRenderer;
  state: ReturnType<typeof memory>;
  invalidate: () => void;
  preview: (version: number, signal: AbortSignal) => Promise<ArrayBuffer>;

  read: <T>(path: string, body?: object) => Promise<T>;
}
export interface Layer {
  group: Group;
  packet?: (id: string, p: Packet, color: number) => void;
  video?: (id: string, video: HTMLVideoElement) => void;
  frame?: (ms: number) => void;
  leave?: (id: string) => void;
  dispose?: () => void | Promise<void>;
}
export type Factory = (context: Context) => Layer;
