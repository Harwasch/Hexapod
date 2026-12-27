/** Android Chrome's WebXR: the device's own metric camera position, depth and image.
 *
 * immersive-ar with `camera-access` gives each frame's camera image aligned with the
 * view, the view's pose in a gravity-aligned `local` space (metres, +Y up, the camera
 * looking down -Z, as the live protocol wants) and its projection, from which the
 * normalized intrinsics follow. `depth-sensing` adds ARCore depth on the CPU. None of
 * this exists in Safari, so the page falls back to plain video there.
 *
 * Not yet run on a real Android phone: the shapes follow the WebXR specs and Chrome's
 * samples (raw camera access, depth sensing).
 */
import type { Geometry } from "./session";

/* Minimal WebXR typings: TypeScript's DOM library has none of these yet. */
interface XRCameraLike {
  width: number;
  height: number;
}
interface XRViewLike {
  transform: { position: DOMPointReadOnly; orientation: DOMPointReadOnly };
  projectionMatrix: Float32Array;
  camera?: XRCameraLike;
}
interface XRDepthLike {
  width: number;
  height: number;
  getDepthInMeters(x: number, y: number): number;
}
interface XRFrameLike {
  session: XRSessionLike;
  getViewerPose(space: unknown): { views: readonly XRViewLike[] } | null;
  getDepthInformation?(view: XRViewLike): XRDepthLike | null;
}
interface XRSessionLike extends EventTarget {
  updateRenderState(state: { baseLayer: unknown }): void;
  requestReferenceSpace(kind: string): Promise<unknown>;
  requestAnimationFrame(callback: (time: number, frame: XRFrameLike) => void): number;
  end(): Promise<void>;
  depthUsage?: string;
}
interface XRSystemLike {
  isSessionSupported(mode: string): Promise<boolean>;
  requestSession(mode: string, init: object): Promise<XRSessionLike>;
}
declare const XRWebGLLayer: new (session: XRSessionLike, gl: WebGL2RenderingContext) => unknown;
declare const XRWebGLBinding: new (
  session: XRSessionLike,
  gl: WebGL2RenderingContext,
) => { getCameraImage(camera: XRCameraLike): WebGLTexture | null };

function xr(): XRSystemLike | undefined {
  return (navigator as Navigator & { xr?: XRSystemLike }).xr;
}

export async function xrAvailable(): Promise<boolean> {
  try {
    return (await xr()?.isSessionSupported("immersive-ar")) ?? false;
  } catch {
    return false;
  }
}

/** [fx/w, fy/h, cx/w, cy/h] from a WebGL projection, image origin top left. */
export function projectionLens(p: ArrayLike<number>): number[] {
  const at = (i: number) => p[i] ?? 0;
  return [at(0) / 2, at(5) / 2, (1 - at(8)) / 2, (1 + at(9)) / 2];
}

/** Sample a depth source onto the protocol's small grid, axial millimetres. */
export function depthGrid(
  depth: (u: number, v: number) => number,
  portrait: boolean,
): { width: number; height: number; mm: Uint16Array } {
  const width = portrait ? 60 : 80,
    height = portrait ? 80 : 60;
  const mm = new Uint16Array(width * height);
  for (let j = 0; j < height; j++)
    for (let i = 0; i < width; i++) {
      const metres = depth((i + 0.5) / width, (j + 0.5) / height);
      mm[j * width + i] =
        Number.isFinite(metres) && metres > 0 ? Math.min(65535, metres * 1000) : 0;
    }
  return { width, height, mm };
}

export interface XrScan {
  depth: boolean;
  end(): Promise<void>;
}

/** Start an AR session; `frame` gets each camera image with its pose and depth. */
export async function startXr(
  overlay: HTMLElement,
  frame: (image: HTMLCanvasElement, width: number, height: number, geometry: Geometry) => void,
  ended: () => void,
): Promise<XrScan> {
  const system = xr();
  if (!system) throw Error("No WebXR");
  const session = await system.requestSession("immersive-ar", {
    requiredFeatures: ["camera-access", "local"],
    optionalFeatures: ["depth-sensing", "dom-overlay"],
    domOverlay: { root: overlay },
    depthSensing: {
      usagePreference: ["cpu-optimized"],
      dataFormatPreference: ["luminance-alpha", "float32"],
    },
  });
  const gl = document.createElement("canvas").getContext("webgl2", { xrCompatible: true });
  if (!gl) {
    await session.end();
    throw Error("No WebGL2");
  }
  session.updateRenderState({ baseLayer: new XRWebGLLayer(session, gl) });
  const binding = new XRWebGLBinding(session, gl);
  const space = await session.requestReferenceSpace("local");
  const framebuffer = gl.createFramebuffer();
  const image = document.createElement("canvas");
  let pixels = new Uint8ClampedArray(0);
  let last = 0;
  session.addEventListener("end", ended);

  const tick = (time: number, f: XRFrameLike) => {
    session.requestAnimationFrame(tick);
    const view = f.getViewerPose(space)?.views[0];
    if (!view?.camera || time - last < 1000 / 15) return;
    last = time;
    const texture = binding.getCameraImage(view.camera);
    if (!texture) return;
    const { width, height } = view.camera;
    // Read the camera texture back through a framebuffer; rows come bottom up.
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    if (pixels.length !== width * height * 4) pixels = new Uint8ClampedArray(width * height * 4);
    gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    const flipped = new Uint8ClampedArray(pixels.length),
      row = width * 4;
    for (let y = 0; y < height; y++)
      flipped.set(pixels.subarray((height - 1 - y) * row, (height - y) * row), y * row);
    image.width = width;
    image.height = height;
    image.getContext("2d")?.putImageData(new ImageData(flipped, width, height), 0, 0);
    const { position: p, orientation: q } = view.transform;
    const info = f.getDepthInformation?.(view);
    frame(image, width, height, {
      pose: [p.x, p.y, p.z, q.x, q.y, q.z, q.w],
      k: projectionLens(view.projectionMatrix),
      depth: info ? depthGrid((u, v) => info.getDepthInMeters(u, v), height > width) : undefined,
    });
  };
  session.requestAnimationFrame(tick);
  return { depth: session.depthUsage === "cpu-optimized", end: () => session.end() };
}
