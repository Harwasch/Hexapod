import type { Vec3 } from "./frame";
import type { Frame, Result, SimEvent, StartInput } from "./engine";

export type ToWorker = { type: "start"; input: StartInput; speed: number } | { type: "stop" };

export type FromWorker =
  | { type: "ready"; path: Vec3[]; approximate: string[]; live: string[]; loadSeconds: number }
  | { type: "frame"; frame: Frame }
  | { type: "path"; path: Vec3[] }
  | { type: "event"; event: SimEvent }
  | { type: "result"; result: Result; stopped: boolean }
  | { type: "error"; message: string };
