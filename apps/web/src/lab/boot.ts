import { refCode } from "../offers/config";
import type { Tier } from "./world/contracts";

/**
 * Shared loader for the lab pages. The poster image is the first paint (and the LCP); the 3D
 * chunk is fetched only after the page has loaded, the poster and headline are painted and the
 * page has gone idle, or at the visitor's first touch, scroll or key, whichever is first, so it
 * never competes with the first paint for bandwidth. Reduced motion keeps the poster and never
 * loads 3D. The film player (lab/film) boots the same way on a 2D canvas.
 */
export interface MountOptions {
  root: HTMLElement;
  canvas: HTMLCanvasElement;
  tier?: Tier;
  /** ?poster: render the opening frame only, with no overlay, for the poster capture script. */
  poster: boolean;
  /** The visitor touched, scrolled or pressed a key before the scene loaded. */
  engaged?: boolean;
}

export interface LabScene {
  /** Resolves once the first frame is on screen. */
  ready: Promise<void>;
  setPaused(paused: boolean): void;
  fps(): number;
  /** Story progress (0..1), for scroll stories: tests and pacing captures. */
  progress?(): number;
  /** Test and capture hook: put the scene in a named state (page-defined). */
  debug?(command: string): void;
}

export type Mount = (options: MountOptions) => Promise<LabScene>;

declare global {
  interface Window {
    __lab?: { state: string; scene?: LabScene; error?: string };
  }
}

export interface BootOptions {
  /** The scene draws with WebGL2 (default), or with a 2D canvas (the film player). */
  gpu?: boolean;
}

export function boot(load: () => Promise<{ mount: Mount }>, options: BootOptions = {}): void {
  const gpu = options.gpu ?? true;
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
  if (reduced) {
    root.dataset.gl = "still";
    lab.state = "still";
    return;
  }
  const tierParam = params.get("tier");
  const tier =
    tierParam === "high" || tierParam === "mid" || tierParam === "low" ? tierParam : undefined;

  let started = false;
  let engaged = false;
  const run = async () => {
    if (started) return;
    started = true;
    for (const type of triggers) removeEventListener(type, engage);
    // Probed here, not at load: making a GL context is not free, and the poster needs none.
    if (gpu ? !probeGpu().webgl2 : !document.createElement("canvas").getContext("2d")) {
      root.dataset.gl = "none";
      lab.state = "none";
      return;
    }
    lab.state = "loading";
    try {
      const { mount } = await load();
      const scene = await mount({ root, canvas, tier, poster: posterMode, engaged });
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
  const engage = () => {
    engaged = true;
    start();
  };
  const triggers = ["pointerdown", "touchstart", "wheel", "keydown", "scroll"] as const;
  for (const type of triggers) addEventListener(type, engage, { once: true, passive: true });
  if (posterMode) start();
  else {
    const idle = () =>
      void painted(root).then(() =>
        "requestIdleCallback" in window
          ? requestIdleCallback(start, { timeout: 1500 })
          : setTimeout(start, 300),
      );
    if (document.readyState === "complete") idle();
    else addEventListener("load", idle, { once: true });
  }
}

/** Resolves once the poster and the headline's font are decoded and on screen. */
async function painted(root: HTMLElement): Promise<void> {
  const image = root.querySelector<HTMLImageElement>(".lab-poster img");
  await Promise.allSettled([image?.decode(), document.fonts.ready]);
  // A task queued from an animation frame runs after that frame's paint.
  await new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)));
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

/**
 * One throwaway WebGL2 context, made once per page: whether WebGL2 works at all, and the GPU's
 * name (stage.ts picks a tier from it). The context is lost straight away, while the GPU is
 * idle; a context left for the garbage collector is torn down later with a GPU finish, which
 * waits for whatever the scene has queued by then.
 */
export interface GpuProbe {
  webgl2: boolean;
  /** Unmasked renderer string where the browser gives it; "none" without WebGL2. */
  name: string;
}

let probe: GpuProbe | undefined;

export function probeGpu(): GpuProbe {
  if (probe) return probe;
  probe = { webgl2: false, name: "none" };
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    if (gl) {
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      probe = {
        webgl2: true,
        name: String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)),
      };
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
  } catch {
    probe = { webgl2: false, name: "unknown" };
  }
  return probe;
}
