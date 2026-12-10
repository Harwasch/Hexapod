/**
 * The stage: renderer, camera, sky, fog, sun and the frame loop the lab pages share.
 *
 * Tiers decide the expensive parts once (MSAA, pixel ratio, shadow map), and frame times then
 * walk quality down a ladder when a device can't hold its budget: instance counts (the world
 * listens through `onQuality`), then shadows, then pixel ratio. Never back up, so it
 * can't oscillate.
 */
import {
  ACESFilmicToneMapping,
  Color,
  CustomBlending,
  DstColorFactor,
  PlaneGeometry,
  ShaderMaterial,
  SrcColorFactor,
  DirectionalLight,
  FogExp2,
  Matrix4,
  Mesh,
  PCFShadowMap,
  PerspectiveCamera,
  PMREMGenerator,
  Scene,
  SphereGeometry,
  SRGBColorSpace,
  Vector3,
  WebGLRenderer,
  type BufferGeometry,
  type InstancedMesh,
  type Material,
  type Object3D,
  type WebGLRenderTarget,
} from "three";
import {
  CONTACT_OCCLUDER,
  createSkyMaterial,
  FOG_COLOR,
  FOG_DENSITY,
  patchFogChunks,
  SUN_COLOR,
  SUN_DIR,
  SUN_INTENSITY,
} from "./atmosphere";
import type { Stage, StageOptions, Tier } from "./contracts";
import { probeGpu } from "../boot";
import { Slicer } from "./ground";

/** What the stage offers beyond the contract: for the world and the page builders. */
export interface LabStage extends Stage {
  sun: DirectionalLight;
  /** True when the tier came from options or ?tier= (no adaptation then). */
  forced: boolean;
  /** Fraction of the tier's instance counts the world should draw (1, then 0.6, then 0.35). */
  density(): number;
  /** Called when `density()` drops. */
  onQuality(cb: (density: number) => void): void;
  /** Renders a frame synchronously, now (stills, tests). */
  renderNow(): void;
  /**
   * Shows the scene: compiles every program (in parallel where the driver can), draws the
   * first frame, and resolves `ready` once the GPU has finished it, so neither shader
   * compilation nor the first frame stalls the page. No frame is drawn before this.
   */
  present(): Promise<void>;
  /**
   * Held: frames only on demand (requestRender) and the clock stands still, as when paused
   * but without the pause control. Pages hold until the visitor engages or the page is idle.
   */
  setHeld(held: boolean): void;
}

const materialsOf = (o: Object3D): Material[] => {
  const material = (o as { material?: Material | Material[] }).material;
  if (material === undefined) return [];
  return Array.isArray(material) ? material : [material];
};

const ORIGIN = new Vector3();
const Y_UP = new Vector3(0, 1, 0);

const TIERS: readonly Tier[] = ["high", "mid", "low"];
const isTier = (v: unknown): v is Tier => TIERS.includes(v as Tier);

/** The tier named in the page URL (?tier=low), if any. */
export function tierFromUrl(): Tier | undefined {
  if (typeof location === "undefined") return undefined;
  const v = new URLSearchParams(location.search).get("tier");
  return isTier(v) ? v : undefined;
}

export interface TierEnvironment {
  gpu: string;
  touch: boolean;
  cores: number;
  memory?: number;
  userAgent: string;
}

/** A first guess from injected device hints; frame times refine it later. */
export function chooseTier(env: TierEnvironment): Tier {
  const { gpu, touch, cores, userAgent } = env;
  const memory = env.memory ?? 8;
  // iOS browsers use WebKit too, even when their UA names another browser.
  const webKit =
    /iPhone|iPad|iPod/i.test(userAgent) ||
    (/AppleWebKit/i.test(userAgent) && !/Chrome|Chromium|Edg|OPR/i.test(userAgent));
  const fewCores = !webKit && cores <= 4;
  const rules: readonly [boolean, Tier][] = [
    [gpu === "none" || /swiftshader|llvmpipe|softpipe|software|basic render/i.test(gpu), "low"],
    [touch && /Mali-(T|G[357]\d\b)|Adreno(?: \(TM\))? [3-5]\d\d|PowerVR|SGX/i.test(gpu), "low"],
    [touch && /Apple GPU/i.test(gpu), "mid"],
    [touch && (memory <= 3 || fewCores), "low"],
    [touch, "mid"],
    [/(HD|UHD) Graphics/i.test(gpu) || fewCores || memory <= 4, "mid"],
  ];
  return rules.find(([matches]) => matches)?.[1] ?? "high";
}

/** Collect browser hints separately so tier selection can be tested without a GPU. */
export function detectTier(): Tier {
  const nav = navigator as Navigator & { deviceMemory?: number };
  return chooseTier({
    gpu: probeGpu().name,
    memory: nav.deviceMemory,
    cores: nav.hardwareConcurrency || 4,
    touch:
      matchMedia("(pointer: coarse)").matches || /Android|iPhone|iPad|Mobile/i.test(nav.userAgent),
    userAgent: nav.userAgent,
  });
}

const SETTINGS = {
  high: { dpr: 2, msaa: true, shadowMap: 2048, shadowRadius: 3.2, shadowTaps: 9, finish: true },
  mid: { dpr: 1.5, msaa: true, shadowMap: 1024, shadowRadius: 1.6, shadowTaps: 5, finish: false },
  low: { dpr: 1.0, msaa: false, shadowMap: 0, shadowRadius: 0, shadowTaps: 5, finish: false },
} as const;

function createFinish(): {
  scene: Scene;
  material: ShaderMaterial;
  quad: Mesh;
  time: { value: number };
} {
  const time = { value: 0 };
  const material = new ShaderMaterial({
    name: "lab-finish",
    uniforms: { uTime: time },
    vertexShader: /* glsl */ `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = vec4(position.xy, 0.0, 1.0);
      }`,
    fragmentShader: /* glsl */ `
      uniform float uTime;
      varying vec2 vUv;
      float hash(vec2 p) {
        vec3 q = fract(vec3(p.xyx) * 0.1031);
        q += dot(q, q.yzx + 33.33);
        return fract((q.x + q.y) * q.z);
      }
      void main() {
        vec2 c = vUv - 0.5;
        float vignette = 1.0 - 0.2 * smoothstep(0.32, 0.82, length(c * vec2(1.15, 1.0)));
        float grain = hash(gl_FragCoord.xy + fract(uTime * 7.31) * 517.0) - 0.5;
        gl_FragColor = vec4(vec3(0.5 * vignette * (1.0 + grain * 0.04)), 1.0);
      }`,
    depthTest: false,
    depthWrite: false,
    toneMapped: false,
    fog: false,
    blending: CustomBlending,
    blendSrc: DstColorFactor,
    blendDst: SrcColorFactor,
  });
  const quad = new Mesh(new PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  const scene = new Scene();
  scene.add(quad);
  return { scene, material, quad, time };
}

/** The quality ladder, applied one rung at a time after a missed budget. */
export const LADDER = ["density", "density", "shadows", "dpr", "dpr"] as const;

/** Preserve edge detail, up to the tier's starting cap, before spending more pixels. */
export function dprFloor(tier: Tier, devicePixelRatio: number): number {
  return Math.min(SETTINGS[tier].dpr, Math.max(1, Math.min(devicePixelRatio, 1.5)));
}

export async function createStage(opts: StageOptions): Promise<LabStage> {
  const { canvas } = opts;
  const fixedTier = opts.tier ?? tierFromUrl();
  const tier: Tier = fixedTier ?? detectTier();
  const settings = SETTINGS[tier];
  const unpatch = patchFogChunks(settings.shadowTaps);

  const renderer = new WebGLRenderer({
    canvas,
    antialias: settings.msaa,
    powerPreference: "high-performance",
    stencil: false,
  });
  // Program checks are synchronous GL queries: each one waits for the driver to finish
  // compiling. Shipped shaders are known good, so only development builds pay for them.
  renderer.debug.checkShaderErrors = import.meta.env.DEV;
  renderer.outputColorSpace = SRGBColorSpace;
  // A synchronous query, cached after the first call: ask now, while the GPU is idle, not in
  // the first frame, where it would wait for all the work queued before it.
  renderer.capabilities.getMaxAnisotropy();
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.0;
  renderer.shadowMap.enabled = settings.shadowMap > 0;
  // PCFSoftShadowMap is gone in three r186: PCF is now a rotated Vogel disk whose softness is
  // the shadow's radius, so "soft" on high is a wider radius on a bigger map.
  renderer.shadowMap.type = PCFShadowMap;

  let disposed = false;
  const gl = renderer.getContext();
  /** Resolves once the GPU has run every command issued so far, without blocking on it. */
  const gpuIdle = (): Promise<void> => {
    if (!(gl instanceof WebGL2RenderingContext)) return Promise.resolve();
    const sync = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
    if (!sync) return Promise.resolve();
    gl.flush();
    return new Promise((resolve) => {
      const poll = () => {
        if (disposed || gl.getSyncParameter(sync, gl.SYNC_STATUS) === gl.SIGNALED) {
          gl.deleteSync(sync);
          resolve();
        } else setTimeout(poll, 16);
      };
      setTimeout(poll, 16);
    });
  };

  let dprCap: number = settings.dpr;
  const pixelRatio = () => Math.min(window.devicePixelRatio || 1, dprCap);
  renderer.setPixelRatio(pixelRatio());

  const scene = new Scene();
  scene.fog = new FogExp2(FOG_COLOR.clone(), FOG_DENSITY);
  scene.background = new Color(FOG_COLOR);

  const camera = new PerspectiveCamera(40, 1, 0.3, 4200);
  camera.position.set(0, 120, 220);
  camera.lookAt(0, 12, 0);

  // Sky dome, centred on the camera every frame, drawn first.
  const skyMaterial = createSkyMaterial(false);
  const skyDensity = skyMaterial.uniforms.uDensity ?? { value: FOG_DENSITY };
  const sky = new Mesh(new SphereGeometry(2000, 48, 24), skyMaterial);
  sky.name = "sky";
  sky.frustumCulled = false;
  sky.renderOrder = -1000;
  sky.onBeforeRender = (_r, _s, cam) => {
    sky.position.copy(cam.position);
    sky.updateMatrixWorld();
    const fog = scene.fog;
    if (fog instanceof FogExp2) skyDensity.value = fog.density;
  };
  scene.add(sky);

  // Environment: the same sky with a warm ground below, prefiltered once (in its own task).
  await new Slicer().now();
  const envScene = new Scene();
  const envMaterial = createSkyMaterial(true);
  envScene.add(new Mesh(new SphereGeometry(50, 48, 24), envMaterial));
  const pmrem = new PMREMGenerator(renderer);
  const envTarget: WebGLRenderTarget = pmrem.fromScene(envScene, 0, 1, 200);
  pmrem.dispose();
  envMaterial.dispose();
  scene.environment = envTarget.texture;
  scene.environmentIntensity = 0.62;
  // Let the environment bake finish without competing with CPU geometry builders (notably
  // on software GL). Polling the fence keeps input responsive while the GPU works.
  await gpuIdle();

  const sunDir = SUN_DIR.clone();
  const sun = new DirectionalLight(SUN_COLOR, SUN_INTENSITY);
  sun.name = "sun";
  sun.castShadow = settings.shadowMap > 0;
  if (sun.castShadow) {
    sun.shadow.mapSize.set(settings.shadowMap, settings.shadowMap);
    sun.shadow.radius = settings.shadowRadius;
    sun.shadow.bias = -0.0004;
  }
  scene.add(sun, sun.target);

  const lightBasis = new Matrix4();
  const lightInverse = new Matrix4();
  const snapped = new Vector3();
  const setShadowFocus = (center: Vector3, radius: number) => {
    const r = Math.max(radius, 2);
    const shadowCamera = sun.shadow.camera;
    shadowCamera.left = -r;
    shadowCamera.right = r;
    shadowCamera.top = r;
    shadowCamera.bottom = -r;
    shadowCamera.near = 1;
    shadowCamera.far = 2 * r + 500;
    shadowCamera.updateProjectionMatrix();
    // Snap the centre to whole shadow texels in light space so a moving camera does not make
    // shadow edges crawl.
    lightBasis.lookAt(sunDir, ORIGIN, Y_UP);
    lightInverse.copy(lightBasis).invert();
    const texel = (2 * r) / Math.max(settings.shadowMap, 1);
    snapped.copy(center).applyMatrix4(lightInverse);
    snapped.x = Math.round(snapped.x / texel) * texel;
    snapped.y = Math.round(snapped.y / texel) * texel;
    snapped.applyMatrix4(lightBasis);
    sun.target.position.copy(snapped);
    sun.position.copy(snapped).addScaledVector(sunDir, r + 300);
    sun.target.updateMatrixWorld();
    sun.updateMatrixWorld();
    sun.shadow.normalBias = 0.02 + r * 0.0008;
    requestRender();
  };

  // Frame loop.
  const callbacks: ((dt: number, clock: number) => void)[] = [];
  let raf = 0;
  let last = 0;
  let clock = 0;
  let paused = false;
  let held = false;
  /** No frames until present(): the scene is still being built. */
  let presented = false;
  let dirty = true;
  let pageVisible = document.visibilityState !== "hidden";
  let onScreen = true;
  let resolveReady: () => void = () => undefined;
  const ready = new Promise<void>((resolve) => (resolveReady = resolve));

  // Frames per second, and the adaptive ladder.
  const frameTimes: number[] = [];
  let measuredFps = 0;
  let fpsWindowStart = 0;
  let fpsFrames = 0;
  let rung = 0;
  let density = 1;
  let settleUntil = performance.now() + 2500;
  const qualityListeners: ((density: number) => void)[] = [];

  const resize = () => {
    const width = canvas.clientWidth || window.innerWidth;
    const height = canvas.clientHeight || window.innerHeight;
    renderer.setPixelRatio(pixelRatio());
    renderer.setSize(width, height, false);
    camera.aspect = width / Math.max(height, 1);
    camera.updateProjectionMatrix();
    requestRender();
  };

  const stepDown = () => {
    const step = LADDER[rung++];
    if (!step) return;
    if (step === "dpr") {
      dprCap = Math.max(dprFloor(tier, window.devicePixelRatio || 1), dprCap - 0.25);
      resize();
    } else if (step === "density") {
      density = density > 0.7 ? 0.6 : 0.35;
      for (const cb of qualityListeners) cb(density);
    } else if (renderer.shadowMap.enabled) {
      renderer.shadowMap.enabled = false;
      sun.castShadow = false;
      scene.traverse((o) => {
        for (const m of materialsOf(o)) m.needsUpdate = true;
      });
    }
    settleUntil = performance.now() + 2000;
    frameTimes.length = 0;
  };

  const adapt = (now: number, dt: number) => {
    if (fixedTier || paused || now < settleUntil || dt <= 0) return;
    frameTimes.push(dt);
    if (frameTimes.length < 90) return;
    const sorted = [...frameTimes].sort((a, b) => a - b);
    const median = sorted[sorted.length >> 1] ?? 0;
    frameTimes.length = 0;
    // Under ~50 fps at the median: one rung down.
    if (median > 1 / 50) stepDown();
  };

  // Desktop finish: a soft vignette and fine film grain, drawn over the frame in one cheap pass
  // (2x multiply blend: 0.5 leaves a pixel as it is). No bloom: the sun's glow is in the sky.
  const finish = settings.finish ? createFinish() : null;
  // Counted per frame, across both passes (the stats overlay and budgets read it).
  renderer.info.autoReset = false;
  // The contact shade's occluder (atmosphere.ts): its position rides in the fog colour.
  // Looked up once the scene is built (present), never per frame.
  let occluder: Object3D | null | undefined;
  const occluderAt = new Vector3();
  const placeOccluder = () => {
    const fog = scene.fog;
    if (!(fog instanceof FogExp2)) return;
    if (occluder === undefined && presenting) {
      occluder = scene.getObjectByName(CONTACT_OCCLUDER) ?? null;
    }
    if (occluder?.parent && occluder.visible) occluder.getWorldPosition(occluderAt);
    else occluderAt.set(0, -1e5, 0);
    fog.color.setRGB(occluderAt.x, occluderAt.y, occluderAt.z);
  };
  const render = () => {
    renderer.info.reset();
    placeOccluder();
    renderer.render(scene, camera);
    if (finish) {
      finish.time.value = clock;
      const autoClear = renderer.autoClear;
      renderer.autoClear = false;
      renderer.render(finish.scene, camera);
      renderer.autoClear = autoClear;
    }
  };

  const frame = (now: number) => {
    raf = 0;
    if (disposed) return;
    const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
    last = now;
    const step = paused || held ? 0 : dt;
    clock += step;
    for (const cb of callbacks) cb(step, clock);
    render();
    dirty = false;
    fpsFrames++;
    if (now - fpsWindowStart >= 1000) {
      measuredFps = (fpsFrames * 1000) / Math.max(now - fpsWindowStart, 1);
      fpsWindowStart = now;
      fpsFrames = 0;
    }
    if (!held) adapt(now, dt);
    if (!paused && !held) schedule();
  };

  function schedule() {
    if (raf || disposed || !presented || !pageVisible || !onScreen) return;
    if ((paused || held) && !dirty) return;
    raf = requestAnimationFrame(frame);
  }

  function requestRender() {
    dirty = true;
    schedule();
  }

  const halt = () => {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    last = 0;
    fpsFrames = 0;
    fpsWindowStart = performance.now();
  };

  const onVisibility = () => {
    pageVisible = document.visibilityState !== "hidden";
    if (pageVisible) {
      settleUntil = performance.now() + 1500;
      requestRender();
    } else halt();
  };
  document.addEventListener("visibilitychange", onVisibility);

  const intersection =
    typeof IntersectionObserver === "undefined"
      ? null
      : new IntersectionObserver((entries) => {
          const entry = entries[entries.length - 1];
          onScreen = entry ? entry.isIntersecting : true;
          if (onScreen) requestRender();
          else halt();
        });
  intersection?.observe(canvas);

  await new Slicer().now();
  const resizeObserver = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(resize);
  resizeObserver?.observe(canvas);
  window.addEventListener("resize", resize);
  resize();
  setShadowFocus(new Vector3(0, 14, 0), 90);
  // Whatever the caller does next starts in a task of its own.
  await new Slicer().now();

  /**
   * Compiles every program the scene uses, hidden objects too, a part of the scene per time
   * slice. Where the driver compiles in parallel, compileAsync waits for it; elsewhere each
   * new program is queried once, a task at a time, after a fence says the GPU has taken the
   * compile and link commands, so the first frame's program queries find every program done.
   */
  const compileAll = async (slicer: Slicer) => {
    const parts: Object3D[] = [];
    const split = (o: Object3D) => {
      if (o.children.length > 1 && materialsOf(o).length === 0) o.children.forEach(split);
      else parts.push(o);
    };
    scene.children.forEach(split);
    const known = new Set(renderer.info.programs ?? []);
    if (renderer.extensions.has("KHR_parallel_shader_compile")) {
      const compiling: Promise<unknown>[] = [];
      for (const part of parts) {
        compiling.push(renderer.compileAsync(part, camera, scene));
        await slicer.now();
      }
      await Promise.all(compiling);
      return;
    }
    for (const part of parts) {
      renderer.compile(part, camera, scene);
      await slicer.now();
    }
    await gpuIdle();
    // Linking can still be running on the GPU side, and any program query waits for it:
    // ask about one program per task, so no single task waits for more than one link.
    for (const program of renderer.info.programs ?? []) {
      if (known.has(program)) continue;
      await new Promise((resolve) => setTimeout(resolve, 16));
      gl.getProgramParameter(program.program as WebGLProgram, gl.LINK_STATUS);
    }
  };

  let presenting: Promise<void> | null = null;
  function present(): Promise<void> {
    presenting ??= (async () => {
      const slicer = new Slicer(8);
      await compileAll(slicer);
      if (disposed) return;
      // Pose the first frame, then work out the bounding spheres the renderer would otherwise
      // compute inside that frame to cull what it draws (three computes each once, lazily,
      // from the state at the time: posed first, and only for what that frame tests, they
      // come out the same).
      for (const cb of callbacks) cb(0, clock);
      await slicer.now();
      const objects: Object3D[] = [];
      scene.traverseVisible((o) => {
        if (o.frustumCulled) objects.push(o);
      });
      for (const o of objects) {
        const mesh = o as Partial<InstancedMesh> & { geometry?: BufferGeometry };
        if (mesh.isInstancedMesh) {
          if (mesh.boundingSphere === null) mesh.computeBoundingSphere?.();
        } else if (mesh.geometry?.boundingSphere === null) mesh.geometry.computeBoundingSphere();
        await slicer.step();
      }
      await slicer.now();
      if (disposed) return;
      // The first frame (already posed), drawn while the canvas is still hidden under the
      // poster; it fades in once the GPU is done with it.
      render();
      dirty = false;
      last = 0;
      await gpuIdle();
      presented = true;
      resolveReady();
      schedule();
    })();
    return presenting;
  }

  const stage: LabStage = {
    renderer,
    scene,
    camera,
    tier,
    sunDir,
    sun,
    forced: fixedTier !== undefined,
    onFrame(cb) {
      callbacks.push(cb);
    },
    setShadowFocus,
    setPaused(value) {
      if (paused === value) return;
      paused = value;
      last = 0;
      requestRender();
    },
    setHeld(value) {
      if (held === value) return;
      held = value;
      last = 0;
      settleUntil = performance.now() + 2500;
      requestRender();
    },
    present,
    requestRender,
    ready,
    fps: () => measuredFps,
    density: () => density,
    onQuality(cb) {
      qualityListeners.push(cb);
    },
    renderNow() {
      for (const cb of callbacks) cb(0, clock);
      render();
      dirty = false;
    },
    dispose() {
      disposed = true;
      halt();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("resize", resize);
      intersection?.disconnect();
      resizeObserver?.disconnect();
      scene.traverse((o) => {
        (o as { geometry?: BufferGeometry }).geometry?.dispose();
        for (const m of materialsOf(o)) m.dispose();
      });
      envTarget.dispose();
      finish?.material.dispose();
      finish?.quad.geometry.dispose();
      sun.shadow.dispose();
      renderer.dispose();
      unpatch();
    },
  };
  // Development builds only: the stage for capture scripts (triangle and draw-call counts).
  if (import.meta.env.DEV) (window as { __labStage?: LabStage }).__labStage = stage;
  return stage;
}
