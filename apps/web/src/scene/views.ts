import { Boxes, Image } from "lucide-react";
import type { LayerName } from "./stage";
import type { join } from "./room";

/**
 * The two views of a place (product plan, Dec 2026): Scan is the real photos on the real
 * shape; Simulator is the AI's clean copy with separate objects. The plain mesh and the
 * camera trail are no longer views: their layers stay for the live build-up and benches.
 */
export const views = [
  ["Photo", "Scan", Image],
  ["Agent model", "Simulator", Boxes],
] as const;
export type View = (typeof views)[number][0];
/** Always on: the live layer draws only while a sensor is streaming. */
export const overlays = ["Live"] as const;
/** Layers no view shows; kept off so their draw cost is never paid. */
const off: LayerName[] = ["Mesh", "Cameras", "Splat"];
export const defaults: LayerName[] = ["Photo", "Live"];
export function viewOf(on: readonly LayerName[]): View {
  return on.includes("Agent model") ? "Agent model" : "Photo";
}
export function layersFor(view: View): LayerName[] {
  return [view, ...overlays];
}
export function show(session: ReturnType<typeof join>, on: LayerName[]) {
  for (const [layer] of views) session.view.visible(layer, on.includes(layer));
  for (const layer of overlays) session.view.visible(layer, on.includes(layer));
  for (const layer of off) if (!on.includes(layer)) session.view.visible(layer, false);
}
