import { draw, frameCanvas } from "./cardRender";
import type { CardJob } from "./cardModel";

self.onmessage = async ({ data }: MessageEvent<CardJob>) => {
  // Some WebKit versions expose OffscreenCanvas but only support 2D in workers.
  // Probe before downloading the scan and reuse this context for the actual draw.
  const canvas = frameCanvas(data.turn);
  if (!canvas.getContext("webgl2", { alpha: true, antialias: true })) {
    self.postMessage("page");
    return;
  }
  self.postMessage(await draw(data, canvas).catch(() => null));
};
