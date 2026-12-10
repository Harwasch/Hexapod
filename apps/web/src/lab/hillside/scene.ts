/**
 * Hillside: native scroll through the pinned stage drives one story progress, smoothed by a
 * critically damped spring; the camera, the sim time, the rover, the broom, the pins, the map
 * and the counters are all functions of that one number (rig.ts).
 */
import { FogExp2, Points, ShaderMaterial, Vector3 } from "three";
import type { LabScene, Mount } from "../boot";
import { buildPins } from "../world/pins";
import { makePlan, pulledBy, ROW_SPACING, roverAt, type RoverState } from "../world/plan";
import { buildRoverSliced } from "../world/rover";
import { createStage } from "../world/stage";
import { SWATH_ACRES } from "../world/terrain";
import { buildWorld } from "../world/world";
import { Slicer } from "../world/ground";
import { clamp, smooth } from "../world/noise";
import { buildBeacon } from "./beacon";
import {
  beaconAt,
  chaseUntil,
  hazeAt,
  headlineAt,
  hudAt,
  makeShot,
  Rig,
  surveyAt,
  surveyRadiusAt,
  timeAt,
} from "./rig";
import { buildSurvey } from "./survey";

/** Wind clock offset, so the poster and the first live frame share a gust. */
const CLOCK0 = 4;
/** Spring rate (1/s) of the camera's follow of the scroll: settles in about 0.6 s. */
const OMEGA = 7;
/** The visitor's first touch, scroll or key starts the wind. */
const ENGAGE = ["pointerdown", "touchstart", "wheel", "keydown", "scroll"] as const;

export const mount: Mount = async ({ root, canvas, tier, poster, engaged }) => {
  const stage = await createStage({ canvas, tier });
  const { scene, camera } = stage;
  const plan = makePlan();
  const slicer = new Slicer();
  await slicer.now();
  const rover = await buildRoverSliced(stage.tier, slicer);
  await slicer.now();
  const pins = buildPins(plan, stage.tier);
  // The mast head (rover.ts MAST: x -0.655, head 1.3 m), a little above the camera housing.
  const beacon = buildBeacon({ x: -0.655, y: 1.46, z: 0 });
  rover.object.add(beacon.object);
  scene.add(rover.object, pins.object);
  const world = await buildWorld(stage, plan);
  const ground = (x: number, z: number) => world.groundHeight(x, z);
  const survey = buildSurvey(ground);
  scene.add(survey.mesh);
  // From the air the pins are the map: their glow grows with the camera's distance (pins.ts
  // keeps a few-pixel floor; this makes 412 of them read as a field, not dust). Up close it is
  // smaller, a pin head and not a flare beside the rover.
  const glow = pins.object.getObjectByName("pin-glow");
  const glowSize =
    glow instanceof Points && glow.material instanceof ShaderMaterial
      ? (glow.material.uniforms.uSize as { value: number } | undefined)
      : undefined;
  const glowBase = glowSize?.value ?? 0.45;
  // Warmer than the paint pink: from the air the pins are a record of work, not candy.
  const glowColor =
    glow instanceof Points && glow.material instanceof ShaderMaterial
      ? (glow.material.uniforms.uColor as { value: Vector3 } | undefined)
      : undefined;
  glowColor?.value.set(1, 0.3, 0.42);
  const fog = scene.fog instanceof FogExp2 ? scene.fog : null;
  const fogBase = fog?.density ?? 0;

  const timeline = { chaseT: chaseUntil(plan), duration: plan.duration };
  const state = {} as RoverState;
  roverAt(plan, timeline.chaseT, state);
  const rig = new Rig(ground, state);
  const maxCovered = roverAt(plan, plan.duration, {} as RoverState).covered;

  // Broom: rooted (0), in the gripper (1), gone (2). Only changes touch the instances.
  const n = plan.targets.length;
  const broomState = new Int8Array(n);
  const roots = plan.targets.map((t) => new Vector3(t.x, world.groundHeight(t.x, t.z) - 0.04, t.z));
  const origin = new Vector3();
  let carriedLast = -1;
  const syncBroom = (t: number, carried: ReturnType<typeof rover.update>) => {
    let changed = false;
    const holding = carried ? carried.target : -1;
    for (let i = 0; i < n; i++) {
      const target = plan.targets[i];
      if (!target) continue;
      const want = i === holding ? 1 : t >= target.pulledAt ? 2 : 0;
      if (want === broomState[i] && want !== 1) continue;
      if (want === 1 && carried) world.broom.place(i, carried.root, carried.scale, carried.lean);
      else if (want === 0) world.broom.place(i, roots[i] ?? origin, target.scale, 0);
      else world.broom.hide(i);
      broomState[i] = want;
      changed = true;
    }
    if (changed || carriedLast !== holding) world.broom.contacts.instanceMatrix.needsUpdate = true;
    carriedLast = holding;
  };

  // Overlay.
  const h1 = root.querySelector<HTMLElement>(".lab-h1");
  const pulledOut = root.querySelector<HTMLOutputElement>("[data-pulled]");
  const acresOut = root.querySelector<HTMLOutputElement>("[data-acres]");
  const pin = root.querySelector<HTMLElement>(".lab-pin");
  let shownPulled = -1;
  let shownAcres = "";
  let shownH1 = -1;
  let shownHud = -1;
  const hud = (q: number, t: number) => {
    const pulled = pulledBy(plan, t);
    if (pulled !== shownPulled && pulledOut) pulledOut.value = String((shownPulled = pulled));
    const acres = clamp(state.covered / maxCovered) * SWATH_ACRES;
    const text = acres < 0.095 ? acres.toFixed(2) : acres.toFixed(1);
    if (text !== shownAcres && acresOut) acresOut.value = shownAcres = text;
    const a = Math.round(headlineAt(q) * 100) / 100;
    if (a !== shownH1) {
      root.style.setProperty("--h1", String((shownH1 = a)));
      if (h1) h1.style.visibility = a > 0 ? "" : "hidden";
    }
    const b = Math.round(hudAt(q) * 100) / 100;
    if (b !== shownHud) root.style.setProperty("--hud", String((shownHud = b)));
  };

  // Scroll: progress through the pinned stage, read on scroll and on resize only.
  let top = 0;
  let range = 1;
  const measure = () => {
    top = root.getBoundingClientRect().top + window.scrollY;
    range = Math.max(1, root.offsetHeight - (pin?.offsetHeight ?? window.innerHeight));
  };
  const read = () => clamp((window.scrollY - top) / range);
  measure();
  let target = poster ? 0 : read();
  const spring = { x: target, v: 0 };
  const onScroll = () => {
    target = read();
    stage.requestRender();
  };
  const onResize = () => {
    measure();
    onScroll();
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize);
  const resizeObserver =
    typeof ResizeObserver === "undefined" ? null : new ResizeObserver(onResize);
  resizeObserver?.observe(root);

  const shot = makeShot();
  const focus = new Vector3(Infinity, 0, 0);
  let focusRadius = 0;
  let lastNow = 0;
  let snap = true;
  /** Look-development: a fixed camera from debug("cam=x,y,z,lx,ly,lz,fov"). */
  let override: number[] | null = null;
  let fogOverride = false;

  const apply = (q: number, dt: number, clock: number) => {
    const t = timeAt(q, timeline);
    roverAt(plan, t, state);
    let carried = rover.update(state, plan, t, dt);
    if (snap) {
      rover.settle();
      carried = rover.update(state, plan, t, 0);
      snap = false;
    }
    syncBroom(t, carried);

    rig.shot(q, state, camera.aspect, shot);
    if (override) {
      shot.pos.set(override[0] ?? 0, override[1] ?? 0, override[2] ?? 0);
      shot.look.set(override[3] ?? 0, override[4] ?? 0, override[5] ?? 0);
      shot.fov = override[6] ?? 30;
    }
    camera.position.copy(shot.pos);
    if (Math.abs(camera.fov - shot.fov) > 1e-4) {
      camera.fov = shot.fov;
      camera.updateProjectionMatrix();
    }
    camera.lookAt(shot.look);

    world.update(CLOCK0 + clock);
    pins.update(t, CLOCK0 + clock);
    if (glowSize) glowSize.value = glowBase * (0.6 + 3.4 * smooth(12, 110, shot.radius));
    survey.set(surveyAt(q), state.z + ROW_SPACING / 2, state.x, state.z, surveyRadiusAt(q));
    beacon.set(
      beaconAt(q) * smooth(10, 30, shot.pos.distanceTo(rover.object.position)),
      CLOCK0 + clock,
    );
    if (fog && !fogOverride) fog.density = fogBase * hazeAt(q);

    // The shadow map follows the subject, re-aimed only when it has drifted.
    const drift = focus.distanceTo(shot.focus);
    if (drift > shot.radius * 0.06 || Math.abs(Math.log(shot.radius / (focusRadius || 1))) > 0.08) {
      focus.copy(shot.focus);
      focusRadius = shot.radius;
      stage.setShadowFocus(focus, focusRadius);
    }
    hud(q, t);
  };

  stage.onFrame((_dt, clock) => {
    const now = performance.now();
    const dt = lastNow ? Math.min((now - lastNow) / 1000, 0.1) : 0;
    lastNow = now;
    // Exact critically damped step toward the scroll target: no overshoot, no jitter.
    const x = spring.x - target;
    const e = Math.exp(-OMEGA * dt);
    const k = (spring.v + OMEGA * x) * dt;
    spring.v = (spring.v - OMEGA * k) * e;
    spring.x = target + (x + k) * e;
    if (Math.abs(spring.x - target) < 1e-5 && Math.abs(spring.v) < 1e-4) {
      spring.x = target;
      spring.v = 0;
    } else {
      stage.requestRender();
    }
    apply(spring.x, dt, clock);
  });

  if (poster) stage.setPaused(true);
  // Until the visitor engages, the opening frame stands still (no wind): nothing is drawn
  // that nobody asked for.
  const engage = () => {
    stage.setHeld(false);
    for (const type of ENGAGE) removeEventListener(type, engage);
  };
  if (!poster && !engaged) {
    stage.setHeld(true);
    for (const type of ENGAGE) addEventListener(type, engage, { passive: true });
  }
  stage.requestRender();
  void stage.present();

  const jump = (q: number) => {
    target = spring.x = clamp(q);
    spring.v = 0;
    snap = true;
    window.scrollTo(0, top + target * range);
    stage.renderNow();
  };

  const labScene: LabScene = {
    ready: stage.ready,
    setPaused: (paused) => stage.setPaused(paused),
    fps: () => stage.fps(),
    debug(command) {
      const [key, value] = command.split("=");
      if (key === "p") jump(Number(value));
      if (key === "fog" && fog) {
        fogOverride = value !== "";
        fog.density = fogOverride ? Number(value) : fogBase;
        stage.renderNow();
      }
      if (key === "cam") {
        override = value ? value.split(",").map(Number) : null;
        stage.renderNow();
      }
    },
  };
  return labScene;
};
