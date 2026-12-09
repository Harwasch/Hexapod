import { refCode } from "../offers/config";
import type { Tier } from "./world/contracts";

/**
 * Shared loader for the lab pages. The poster image is the first paint (and the LCP); the 3D
 * chunk is fetched only after the page has loaded and gone idle, or at the visitor's first
 * touch, scroll or key, whichever is first. Reduced motion keeps the poster and never loads 3D.
 */
export interface MountOptions {
  root: HTMLElement;
  canvas: HTMLCanvasElement;
  tier?: Tier;
  /** ?poster: render the opening frame only, with no overlay, for the poster capture script. */
  poster: boolean;
}

export interface LabScene {
  /** Resolves once the first frame is on screen. */
  ready: Promise<void>;
  setPaused(paused: boolean): void;
  fps(): number;
  /** Test and capture hook: put the scene in a named state (page-defined). */
  debug?(command: string): void;
}

export type Mount = (options: MountOptions) => Promise<LabScene>;

declare global {
  interface Window {
    __lab?: { state: string; scene?: LabScene; error?: string };
  }
}

export function boot(load: () => Promise<{ mount: Mount }>): void {
  const params = new URLSearchParams(location.search);
  const root = document.querySelector<HTMLElement>("[data-lab-stage]");
  const canvas = root?.querySelector<HTMLCanvasElement>("canvas.lab-gl");
  const pause = root?.querySelector<HTMLButtonElement>("[data-pause]");
  const lab: NonNullable<Window["__lab"]> = (window.__lab = { state: "poster" });
  carryRef();
  if (!root || !canvas) return;
  const posterMode = params.has("poster");
  if (posterMode) document.body.dataset.poster = "";
  const reduced =
    !posterMode && (params.has("still") || matchMedia("(prefers-reduced-motion: reduce)").matches);
  if (reduced || !webgl()) {
    root.dataset.gl = reduced ? "still" : "none";
    lab.state = root.dataset.gl;
    return;
  }
  const tierParam = params.get("tier");
  const tier =
    tierParam === "high" || tierParam === "mid" || tierParam === "low" ? tierParam : undefined;

  let started = false;
  const run = async () => {
    if (started) return;
    started = true;
    for (const type of triggers) removeEventListener(type, start);
    lab.state = "loading";
    try {
      const { mount } = await load();
      const scene = await mount({ root, canvas, tier, poster: posterMode });
      lab.scene = scene;
      await scene.ready;
      root.dataset.gl = "live";
      lab.state = "live";
      if (pause) wirePause(pause, scene);
      if (params.has("fps")) showFps(scene);
    } catch (error) {
      root.dataset.gl = "none";
      lab.state = "error";
      lab.error = String(error);
    }
  };
  const start = () => void run();
  const triggers = ["pointerdown", "touchstart", "wheel", "keydown", "scroll"] as const;
  for (const type of triggers) addEventListener(type, start, { once: true, passive: true });
  if (posterMode) start();
  else {
    const idle = () =>
      "requestIdleCallback" in window
        ? requestIdleCallback(start, { timeout: 1500 })
        : setTimeout(start, 300);
    if (document.readyState === "complete") idle();
    else addEventListener("load", idle, { once: true });
  }
}

function webgl(): boolean {
  try {
    return !!document.createElement("canvas").getContext("webgl2");
  } catch {
    return false;
  }
}

function wirePause(button: HTMLButtonElement, scene: LabScene): void {
  button.hidden = false;
  button.addEventListener("click", () => {
    const paused = button.dataset.state === "playing";
    scene.setPaused(paused);
    button.dataset.state = paused ? "paused" : "playing";
    button.setAttribute("aria-label", paused ? "Play animation" : "Pause animation");
  });
}

function showFps(scene: LabScene): void {
  const meter = document.createElement("output");
  meter.className = "lab-fps";
  document.body.append(meter);
  setInterval(() => (meter.value = `${Math.round(scene.fps())} fps`), 500);
}

/** A campaign ref follows the visitor to the reservation form. */
function carryRef(): void {
  const ref = refCode(location.search);
  if (!ref) return;
  for (const link of document.querySelectorAll<HTMLAnchorElement>("a[data-reserve]")) {
    const target = new URL(link.href);
    target.searchParams.set("ref", ref);
    link.href = target.href;
  }
}
