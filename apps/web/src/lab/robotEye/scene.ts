/**
 * Robot's eye: the live feed from the rover's mast camera as it works row 0, with the
 * perception overlay, and a Scan mode that orbits the point cloud the rover has built.
 *
 * One stage and one scene serve both views: Camera shows the world through rover.eye; Scan
 * hides the world and sky and shows the scan points around the same rover and pins. A switch
 * (or the loop's cut back to the start) cross-fades from a snapshot of the last frame.
 *
 * Debug hooks (deterministic QA): "t=12.5" sim time, "mode=scan|camera", "az=0.4" extra orbit
 * azimuth (radians), "zoom=0..1" scan pull-back.
 */
import {
  BufferGeometry,
  Color,
  Float32BufferAttribute,
  Group,
  LineBasicMaterial,
  LineSegments,
  Quaternion,
  Vector3,
  type Object3D,
} from "three";
import type { LabScene, Mount } from "../boot";
import type { Carried } from "../world/contracts";
import { clamp, ease, lerp, smooth } from "../world/noise";
import { BROOM_HEIGHT } from "../world/broom";
import { buildPins } from "../world/pins";
import { makePlan, pulledBy, roverAt, type RoverState, type Segment } from "../world/plan";
import { buildRoverSliced } from "../world/rover";
import { Slicer } from "../world/ground";
import { createStage } from "../world/stage";
import { buildWorld } from "../world/world";
import { createHud, LOCK_LEAD, type HudFrame, type Lock } from "./hud";
import { buildScan } from "./scan";

type Mode = "camera" | "scan";

const ACRE = 4046.86;
/** Extra downward look added to the mast camera, so the arm's work sits in frame. */
const PITCH = 0.2;
/** The scan front: a plant counts as seen once the rover is within this of it. */
const SEEN = 9.5;
const SCAN_BG = new Color("#1c170f");

const yieldTask = () => new Promise<void>((resolve) => setTimeout(resolve, 0));
const afterIdle = (run: () => void) =>
  "requestIdleCallback" in window
    ? requestIdleCallback(run, { timeout: 1000 })
    : setTimeout(run, 200);

export const mount: Mount = async ({ root, canvas, tier, poster }) => {
  const stage = await createStage({ canvas, tier });
  const { scene, camera, renderer } = stage;
  const plan = makePlan();
  const world = await buildWorld(stage, plan);
  const slicer = new Slicer();
  await slicer.now();
  const rover = await buildRoverSliced(stage.tier, slicer);
  await slicer.now();
  const pins = buildPins(plan, stage.tier);
  scene.add(rover.object, pins.object);
  const sky = scene.getObjectByName("sky");
  const daylight = scene.background;

  // The loop: row 0, from the start to a few seconds after its last pull.
  const rowPulls = plan.segments.filter(
    (s): s is Extract<Segment, { kind: "pull" }> => s.kind === "pull" && s.row === 0,
  );
  const lastPull = rowPulls[rowPulls.length - 1];
  const LOOP = (lastPull ? lastPull.t1 : 60) + 5;
  const loopTargets = rowPulls.map((s) => s.target);
  const scratch = {} as RoverState;
  const roverX = (t: number) => roverAt(plan, t, scratch).x;
  const START_X = roverX(0);
  const END_X = roverX(LOOP);
  const seen = (x: number, z: number) => state.x >= x - SEEN + 0.55 * Math.abs(z - state.z);

  const scan = await buildScan({
    tier: stage.tier,
    plan,
    loop: LOOP,
    roverX,
    oaks: world.oaks,
    ground: (x, z) => world.groundHeight(x, z),
    background: SCAN_BG,
    yieldNow: yieldTask,
  });
  scan.points.visible = false;
  scene.add(scan.points);

  // The camera's view cone, drawn from the mast in Scan mode.
  const frustum = makeFrustum();
  frustum.visible = false;
  rover.eye.add(frustum);

  // Overlay elements.
  const hudCanvas = root.querySelector<HTMLCanvasElement>(".lab-hud");
  const mapCanvas = root.querySelector<HTMLCanvasElement>(".re-map");
  const fadeCanvas = root.querySelector<HTMLCanvasElement>(".re-fade");
  const pulledOut = root.querySelector<HTMLOutputElement>("[data-pulled]");
  const acresOut = root.querySelector<HTMLOutputElement>("[data-acres]");
  const modeButtons = [...root.querySelectorAll<HTMLButtonElement>("[data-mode]")];
  const hud = hudCanvas && mapCanvas ? createHud(hudCanvas, mapCanvas, stage.tier, plan) : null;

  // --- State --------------------------------------------------------------------------------
  let t = 0;
  let stepDt = 0;
  let shown = 0;
  let mode: Mode = "camera";
  let progress = 0;
  let orbit = 0;
  let drag = 0;
  let zoomOverride = -1;
  let lastPulled = -1;
  let lastAcres = "";
  let pending: Mode | null = null;
  const state = roverAt(plan, 0, {} as RoverState);
  let carried: Carried | null = null;
  const broomState = new Int8Array(plan.targets.length);
  const at = new Vector3();
  const eyePos = new Vector3();
  const eyeQuat = new Quaternion();
  // Eye frame (+x forward) to camera frame (-z forward), looking down a little.
  const fix = new Quaternion()
    .setFromAxisAngle(new Vector3(0, 1, 0), -Math.PI / 2)
    .multiply(new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), -PITCH));
  const Y = new Vector3(0, 1, 0);
  const X = new Vector3(1, 0, 0);
  const gimbalQ = new Quaternion();
  const turnQ = new Quaternion();
  const aim = new Vector3();
  const inv = new Quaternion();
  /** The gimbal: glances from plant to plant, on springs (yaw, pitch; value and velocity). */
  const gimbal = { yaw: 0, vy: 0, pitch: 0, vp: 0, snap: true };
  const focus = new Vector3(Infinity, 0, 0);
  const look = new Vector3();
  const lock: Lock = { target: -1, t0: 0 };
  const frame: HudFrame = {
    t: 0,
    camera,
    rover: state,
    carried: null,
    lock: null,
    seenX: seen,
    startX: START_X,
    rowEnd: END_X,
  };

  /** Plants: rooted until the gripper closes, carried, then gone into the bin. */
  const syncBroom = () => {
    let changed = false;
    for (const i of loopTargets) {
      const p = plan.targets[i];
      if (!p) continue;
      const want = carried?.target === i ? 1 : t >= p.pulledAt ? 2 : 0;
      if (want === 1 && carried) {
        // Swinging to the bin the plant passes a hand's width from the lens: the camera sees
        // it go, not a frame full of stems.
        at.copy(carried.root).y += 0.5 * BROOM_HEIGHT * carried.scale;
        if (mode === "camera" && at.distanceTo(eyePos) < 1.05) world.broom.hide(i);
        else world.broom.place(i, carried.root, carried.scale, carried.lean);
        changed = true;
      } else if (want !== broomState[i]) {
        if (want === 0) {
          at.set(p.x, world.groundHeight(p.x, p.z) - 0.04, p.z);
          world.broom.place(i, at, p.scale, 0);
        } else world.broom.hide(i);
        changed = true;
      }
      broomState[i] = want;
    }
    if (changed) world.broom.contacts.instanceMatrix.needsUpdate = true;
  };

  const lockAt = (time: number): Lock | null => {
    for (const s of rowPulls) {
      const t0 = s.t0 - LOCK_LEAD;
      if (time < t0) return null;
      const target = plan.targets[s.target];
      if (target && time < target.pulledAt) {
        lock.target = s.target;
        lock.t0 = t0;
        return lock;
      }
    }
    return null;
  };

  // FOV by aspect: a believable mast camera, wide on a desktop, tall on a phone.
  const fovFor = (aspect: number) => {
    const hfov = lerp(42, 74, smooth(0.45, 1.7, aspect));
    const v = 2 * Math.atan(Math.tan((hfov * Math.PI) / 360) / aspect);
    return Math.min((v * 180) / Math.PI, 70);
  };

  const placeCamera = () => {
    if (mode === "camera") {
      rover.eye.getWorldPosition(eyePos);
      rover.eye.getWorldQuaternion(eyeQuat);
      camera.position.copy(eyePos);
      const fov = fovFor(camera.aspect);
      if (camera.fov !== fov || camera.near !== 0.12) {
        camera.fov = fov;
        camera.near = 0.12;
        camera.updateProjectionMatrix();
      }
      aimGimbal();
      camera.quaternion.copy(eyeQuat).multiply(gimbalQ);
    } else {
      const zoom = zoomOverride >= 0 ? zoomOverride : smooth(0.3, 1, progress);
      const tall = camera.aspect < 1;
      const dist = lerp(tall ? 21 : 16, tall ? 40 : 32, ease(zoom));
      const elev = lerp(0.5, 0.9, zoom);
      // A phone looks down the row from behind; a desktop from the downhill side.
      const az = (tall ? -1.2 : -0.75) + orbit + drag;
      // Look a little behind the rover, so the trail fills the frame and the rover leads it.
      look.set(state.x - lerp(4, 12, zoom), state.z, 0);
      const gx = look.x;
      const gz = state.z;
      look.set(gx, world.groundHeight(gx, gz) + 0.6, gz);
      camera.position.set(
        gx + Math.sin(az) * Math.cos(elev) * dist,
        look.y + Math.sin(elev) * dist,
        gz + Math.cos(az) * Math.cos(elev) * dist,
      );
      camera.lookAt(look);
      const fov = tall ? 52 : 38;
      if (camera.fov !== fov || camera.near !== 0.3) {
        camera.fov = fov;
        camera.near = 0.3;
        camera.updateProjectionMatrix();
      }
    }
    camera.updateMatrixWorld();
  };

  /**
   * Where the perception camera looks: the plant being pulled (and its spot for a moment after),
   * else the next one ahead. The mast head already turns part way; the gimbal turns the rest,
   * leaving the plant a little off centre, as a tracking camera does.
   */
  const aimGimbal = () => {
    let goalYaw = 0;
    let goalPitch = 0;
    let target = -1;
    let resolved = false;
    for (const s of rowPulls) {
      const p = plan.targets[s.target];
      if (p && t < s.t1) {
        target = s.target;
        resolved = t >= p.pulledAt;
        break;
      }
    }
    const p = target >= 0 ? plan.targets[target] : undefined;
    if (p) {
      // The plant, then (once it is out) the spot it came from, while it swings to the bin.
      aim.set(p.x, p.y + (resolved ? 0 : 0.4 * p.scale), p.z).sub(eyePos);
      const ahead = Math.hypot(aim.x, aim.z);
      inv.copy(eyeQuat).multiply(fix).invert();
      aim.applyQuaternion(inv);
      const yaw = Math.atan2(-aim.x, -aim.z);
      const pitch = Math.atan2(aim.y, Math.hypot(aim.x, aim.z));
      const near = smooth(14, 5, ahead);
      // Far off, a glance toward the side the next plant is on; close, the plant itself.
      goalYaw = clamp(
        yaw * 0.72 * near +
          Math.sign(yaw) * (0.3 + 0.16 * smooth(1, 1.7, camera.aspect)) * (1 - 0.45 * near),
        -0.8,
        0.8,
      );
      goalPitch = clamp(pitch * (resolved ? 0.8 : 0.55) * near, -0.5, 0.06);
    }
    // Keep the horizon in frame: the view never drops below about a third of its height.
    aim.set(0, 0, -1).applyQuaternion(inv.copy(eyeQuat).multiply(fix));
    const base = Math.asin(clamp(aim.y, -1, 1));
    const half = (camera.fov * Math.PI) / 360;
    // ...and the rover's own deck stays a strip along the bottom: its lower edge at about -50°.
    const low = Math.max(-0.6 * half, half - 0.87);
    goalPitch = clamp(base + goalPitch, low, 0.1) - base;
    const dt = Math.min(stepDt, 0.05);
    if (gimbal.snap || dt <= 0) {
      if (gimbal.snap) {
        gimbal.yaw = goalYaw;
        gimbal.pitch = goalPitch;
        gimbal.vy = gimbal.vp = 0;
        gimbal.snap = false;
      }
    } else {
      // Critically damped, about half a second to settle: a deliberate glance.
      const w = 6.5;
      gimbal.vy += (w * w * (goalYaw - gimbal.yaw) - 2 * w * gimbal.vy) * dt;
      gimbal.yaw += gimbal.vy * dt;
      gimbal.vp += (w * w * (goalPitch - gimbal.pitch) - 2 * w * gimbal.vp) * dt;
      gimbal.pitch += gimbal.vp * dt;
    }
    gimbalQ.copy(fix).multiply(turnQ.setFromAxisAngle(Y, gimbal.yaw));
    gimbalQ.multiply(turnQ.setFromAxisAngle(X, gimbal.pitch));
    frustum.quaternion.copy(gimbalQ);
  };

  const applyMode = (next: Mode) => {
    mode = next;
    const scanning = next === "scan";
    world.object.visible = !scanning;
    if (sky) sky.visible = !scanning;
    scan.points.visible = scanning;
    frustum.visible = scanning;
    scene.background = scanning ? SCAN_BG : daylight;
    root.dataset.mode = next;
    for (const b of modeButtons) b.setAttribute("aria-pressed", String(b.dataset.mode === next));
  };

  /** Snapshot the frame on screen into the fade canvas, to cross-fade into whatever is next. */
  const snapshot = () => {
    if (!fadeCanvas) return;
    const fctx = fadeCanvas.getContext("2d");
    if (!fctx) return;
    renderer.render(scene, camera);
    if (fadeCanvas.width !== canvas.width || fadeCanvas.height !== canvas.height) {
      fadeCanvas.width = canvas.width;
      fadeCanvas.height = canvas.height;
    }
    fctx.drawImage(canvas, 0, 0);
    fadeCanvas.classList.remove("re-fading");
    fadeCanvas.style.opacity = "1";
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        fadeCanvas.classList.add("re-fading");
        fadeCanvas.style.opacity = "0";
      }),
    );
  };

  const setMode = (next: Mode, fade = true) => {
    if (next === mode) return;
    if (fade && !poster) snapshot();
    applyMode(next);
    stage.requestRender();
  };

  const jumpTo = (time: number) => {
    t = clamp(time, 0, LOOP);
    rover.settle();
    gimbal.snap = true;
  };

  // --- Frame --------------------------------------------------------------------------------
  const step = (dt: number, clock: number) => {
    if (pending) {
      setMode(pending);
      pending = null;
    }
    stepDt = poster ? 0 : dt;
    if (!poster) {
      t += dt;
      shown += dt;
      if (mode === "scan") orbit += dt * 0.035;
    }
    if (t >= LOOP) {
      // The cut back to the start: snapshot the end of the row, fade into the beginning.
      snapshot();
      t = 0;
      world.broom.reset();
      broomState.fill(0);
      rover.settle();
      gimbal.snap = true;
    }
    roverAt(plan, t, state);
    carried = rover.update(state, plan, t, dt);
    syncBroom();
    pins.update(t, clock);
    scan.update(t);
    placeCamera();
    world.update(clock);
    // Shadows follow the work, re-aimed once the rover has moved half a metre.
    if (Math.abs(state.x - focus.x) > 0.5) {
      focus.set(state.x + (mode === "camera" ? 5 : 0), state.z, 0);
      const fx = focus.x;
      focus.set(fx, world.groundHeight(fx, state.z), state.z);
      stage.setShadowFocus(focus, mode === "camera" ? 13 : 16);
      focus.x = state.x;
    }

    frame.t = t;
    frame.carried = carried;
    frame.lock = lockAt(t);
    hud?.draw(frame, mode === "camera" && !poster, root.dataset.headline === "on");

    const pulled = pulledBy(plan, t);
    if (pulled !== lastPulled && pulledOut) {
      lastPulled = pulled;
      pulledOut.textContent = String(pulled);
    }
    const acres = (state.covered / ACRE).toFixed(3);
    if (acres !== lastAcres && acresOut) {
      lastAcres = acres;
      acresOut.textContent = acres;
    }
    const headline = shown < 4.5 && progress < 0.04 && mode === "camera";
    const want = headline ? "on" : "off";
    if (root.dataset.headline !== want) root.dataset.headline = want;
  };
  stage.onFrame(step);

  // --- Input --------------------------------------------------------------------------------
  let stageTop = 0;
  let stageSpan = 1;
  const measure = () => {
    stageTop = root.getBoundingClientRect().top + window.scrollY;
    stageSpan = Math.max(1, root.offsetHeight - window.innerHeight);
    hud?.resize();
    stage.requestRender();
  };
  let scrollMode: Mode = "camera";
  const onScroll = () => {
    progress = clamp((window.scrollY - stageTop) / stageSpan);
    // Hysteresis: past a third of the story the scan takes over; back near the top, the camera.
    const want: Mode = progress > 0.3 ? "scan" : progress < 0.2 ? "camera" : scrollMode;
    if (want !== scrollMode) {
      scrollMode = want;
      pending = want;
    }
    stage.requestRender();
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", measure);
  if (hudCanvas && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(measure).observe(hudCanvas);
  }
  for (const b of modeButtons) {
    b.addEventListener("click", () => {
      const next = b.dataset.mode === "scan" ? "scan" : "camera";
      setMode(next);
    });
  }
  // Horizontal drag orbits the scan; vertical movement stays the page's (touch-action: pan-y).
  let dragFrom: number | null = null;
  let dragBase = 0;
  canvas.addEventListener("pointerdown", (e) => {
    if (mode !== "scan") return;
    dragFrom = e.clientX;
    dragBase = drag;
  });
  canvas.addEventListener("pointermove", (e) => {
    if (dragFrom === null) return;
    drag = dragBase - (e.clientX - dragFrom) * 0.009;
    stage.requestRender();
  });
  const endDrag = () => (dragFrom = null);
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("pointerleave", endDrag);

  measure();
  onScroll();
  pending = null;
  applyMode(progress > 0.3 ? "scan" : "camera");
  scrollMode = mode;
  rover.settle();
  // ?hold starts paused (QA on software GL, where a running loop starves the page).
  if (poster || new URLSearchParams(location.search).has("hold")) stage.setPaused(true);
  // The feed starts once its first frame is on screen and the page has gone idle.
  stage.setHeld(true);
  stage.requestRender();
  void stage.present().then(() => afterIdle(() => stage.setHeld(false)));

  const labScene: LabScene & { info: { loop: number; pulls: number[] } } = {
    info: { loop: LOOP, pulls: rowPulls.map((s) => s.t0) },
    ready: stage.ready,
    setPaused: (paused) => stage.setPaused(paused),
    fps: () => stage.fps(),
    debug(command) {
      const [key, raw] = command.split("=");
      const value = Number(raw);
      if (key === "t" && Number.isFinite(value)) {
        jumpTo(value);
        shown = value;
      } else if (key === "mode") applyMode(raw === "scan" ? "scan" : "camera");
      else if (key === "az" && Number.isFinite(value)) {
        orbit = 0;
        drag = value;
      } else if (key === "zoom" && Number.isFinite(value)) zoomOverride = value;
      stage.requestRender();
    },
  };
  return labScene;
};

function makeFrustum(): Object3D {
  const len = 4.5;
  const hx = Math.tan((62 * Math.PI) / 360) * len;
  const hy = Math.tan((40 * Math.PI) / 360) * len;
  // Camera frame: -z forward, +y up, +x right.
  const c = [
    [-hx, hy, -len],
    [hx, hy, -len],
    [hx, -hy, -len],
    [-hx, -hy, -len],
  ] as const;
  const v: number[] = [];
  for (let i = 0; i < 4; i++) {
    const a = c[i] ?? c[0];
    const b = c[(i + 1) % 4] ?? c[0];
    v.push(0, 0, 0, ...a, ...a, ...b);
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(v, 3));
  const lines = new LineSegments(
    geometry,
    new LineBasicMaterial({ color: "#fff6e4", transparent: true, opacity: 0.3, fog: false }),
  );
  const group = new Group();
  group.add(lines);
  return group;
}
