import { Box, Grid3x3, Image, Radio, Route } from "lucide-react";
import type { LayerName } from "./stage";
import type { join } from "./room";

export const views = [
  ["Photo", "Real", Image],
  ["Mesh", "Shape", Grid3x3],
  ["Agent model", "Model", Box],
] as const;
export const overlays = [
  ["Cameras", "Trail", Route],
  ["Live", "Live", Radio],
] as const;
export const defaults: LayerName[] = ["Photo", "Cameras", "Live"];
export function show(session: ReturnType<typeof join>, on: LayerName[]) {
  for (const [layer] of [...views, ...overlays]) session.view.visible(layer, on.includes(layer));
}
