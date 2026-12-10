/**
 * The story engine: one scenario (scenario.ts) played as a scroll story on the lab stage.
 * Scroll input of any kind drives one story progress at a fixed pace (pacer.ts); the camera,
 * the sim time, the robot, the plants, the pins, the map and the counters are all functions
 * of that one number (rig.ts). Use-case specifics come in as the scenario's data and a few
 * actions (setup and per-frame hooks).
 *
 * Pinning: the stage is a sticky frame inside a tall section, and native scroll is never
 * stopped. Within the section the story follows the scroll's direction at the pace, and never
 * runs more than half a screen ahead of the scroll position (pacer.ts `ceiling`): a slow
 * scroll holds it back, so it cannot finish while pinned scroll is left. A page that has run
 * ahead pulls it along, faster the further ahead (pacer.ts `capAt`, `pageAt`), so a normal
 * scroll still sees the final frame while the stage is pinned. Past the section's
 * end, a story still running plays on by itself at the same pace while the next block slides
 * up over it; back at the very top it rewinds to the opening frame the same way. A stage that
 * has left the screen entirely just jumps to the end, unseen.
 */
import { FogExp2, Points, ShaderMaterial, Vector3 } from "three";
import type { LabScene, Mount } from "../boot";
import { buildPins } from "../world/pins";
import { pulledBy, roverAt, ROW_SPACING, type Plan, type RoverState } from "../world/plan";
import { buildRoverSliced } from "../world/rover";
import { createStage, type LabStage } from "../world/stage";
import { SWATH_ACRES } from "../world/terrain";
import { buildWorld, type LabWorld } from "../world/world";
import { Slicer } from "../world/ground";
import { clamp, smooth } from "../world/noise";
import type { Rover } from "../world/contracts";
import { listen } from "./input";
import { ceiling, FINISH, Pacer, pageAt, type Direction } from "./pacer";
import { plans } from "./plans";
import {
  chaseUntil,
  hazeAt,
  headlineAt,
  hudAt,
  makeShot,
  Rig,
  surveyAt,
  surveyRadiusAt,
  timeAt,
  type Shot,
} from "./rig";
import type { Scenario } from "./scenario";
import { buildSurvey } from "./survey";

/** Wind clock offset, so the poster and the first live frame share a gust. */
const CLOCK0 = 4;
/** The visitor's first touch, scroll or key starts the wind. */
const ENGAGE = ["pointerdown", "touchstart", "wheel", "keydown", "scroll"] as const;
/** Scroll progress through the pinned section past which the story plays on by itself. */
const AUTO_END = 0.985;

/** What a use case's actions can reach. */
export interface StoryContext {
  stage: LabStage;
  world: LabWorld;
  rover: Rover;
  plan: Plan;
  scenario: Scenario;
}

/** Per-frame state handed to an action. */
export interface StoryFrame {
  /** Story progress, 0..1. */
  q: number;
  /** Sim time, seconds into the work. */
  t: number;
  /** Ambient clock (stops when paused). */
  clock: number;
  shot: Shot;
}

export interface Actions {
  setup?(ctx: StoryContext): void | Promise<void>;
  frame?(ctx: StoryContext, frame: StoryFrame): void;
}

export function story(scenario: Scenario, actions: Actions = {}): Mount {
  return async ({ root, canvas, tier, poster, engaged }) => {
    const { beats } = scenario;
    const stage = await createStage({ canvas, tier });
    const { scene, camera } = stage;
    const plan = plans[scenario.plan]();
    const slicer = new Slicer();
    await slicer.now();
    const rover = await buildRoverSliced(stage.tier, slicer);
    await slicer.now();
    const pins = buildPins(plan, stage.tier);
    scene.add(rover.object, pins.object);
    const world = await buildWorld(stage, plan);
    const ground = (x: number, z: number) => world.groundHeight(x, z);
    const survey = buildSurvey(ground, scenario.map.ink);
    scene.add(survey.mesh);
    const ctx: StoryContext = { stage, world, rover, plan, scenario };
    await actions.setup?.(ctx);
    // From the air the pins are the map: their glow grows with the camera's distance (pins.ts
    // keeps a few-pixel floor; this makes hundreds of them read as a field, not dust). Up
    // close it is smaller, a pin head and not a flare beside the robot.
    const glow = pins.object.getObjectByName("pin-glow");
    const uniforms =
      glow instanceof Points && glow.material instanceof ShaderMaterial
        ? (glow.material.uniforms as {
            uSize?: { value: number };
            uColor?: { value: Vector3 };
          })
        : {};
    const glowBase = uniforms.uSize?.value ?? 0.45;
    uniforms.uColor?.value.set(...scenario.map.glow);
    const fog = scene.fog instanceof FogExp2 ? scene.fog : null;
    const fogBase = fog?.density ?? 0;

    const timeline = {
      chaseT: chaseUntil(plan, scenario.chaseUntilX),
      duration: plan.duration,
    };
    const state = {} as RoverState;
    roverAt(plan, timeline.chaseT, state);
    const rig = new Rig(ground, state, scenario.camera, beats);
    const maxCovered = roverAt(plan, plan.duration, {} as RoverState).covered;

    // Plants: rooted (0), in the gripper (1), gone (2). Only changes touch the instances.
    const plants = world[scenario.plant];
    const n = plan.targets.length;
    const plantState = new Int8Array(n);
    const roots = plan.targets.map(
      (t) => new Vector3(t.x, world.groundHeight(t.x, t.z) - 0.04, t.z),
    );
    const origin = new Vector3();
    let carriedLast = -1;
    const syncPlants = (t: number, carried: ReturnType<Rover["update"]>) => {
      let changed = false;
      const holding = carried ? carried.target : -1;
      for (let i = 0; i < n; i++) {
        const target = plan.targets[i];
        if (!target) continue;
        const want = i === holding ? 1 : t >= target.pulledAt ? 2 : 0;
        if (want === plantState[i] && want !== 1) continue;
        if (want === 1 && carried) plants.place(i, carried.root, carried.scale, carried.lean);
        else if (want === 0) plants.place(i, roots[i] ?? origin, target.scale, 0);
        else plants.hide(i);
        plantState[i] = want;
        changed = true;
      }
      if (changed || carriedLast !== holding) plants.contacts.instanceMatrix.needsUpdate = true;
      carriedLast = holding;
    };

    // Overlay: the headline, the counters, the scrims (CSS --h1 and --hud).
    const h1 = root.querySelector<HTMLElement>(".lab-h1");
    const outputs = scenario.counters.map((c) => ({
      key: c.key,
      el: root.querySelector<HTMLOutputElement>(`[data-counter="${c.key}"]`),
      shown: "",
    }));
    let shownH1 = -1;
    let shownHud = -1;
    const counter = (key: Scenario["counters"][number]["key"], t: number) => {
      if (key === "removed") return String(pulledBy(plan, t));
      const acres = clamp(state.covered / maxCovered) * SWATH_ACRES;
      return acres < 0.095 ? acres.toFixed(2) : acres.toFixed(1);
    };
    const hud = (q: number, t: number) => {
      for (const out of outputs) {
        const text = counter(out.key, t);
        if (text !== out.shown && out.el) out.el.value = out.shown = text;
      }
      const a = Math.round(headlineAt(q, beats) * 100) / 100;
      if (a !== shownH1) {
        root.style.setProperty("--h1", String((shownH1 = a)));
        if (h1) h1.style.visibility = a > 0 ? "" : "hidden";
      }
      const b = Math.round(hudAt(q, beats) * 100) / 100;
      if (b !== shownHud) root.style.setProperty("--hud", String((shownHud = b)));
    };

    // Scroll position through the pinned section: read on scroll and resize only.
    const pin = root.querySelector<HTMLElement>(".lab-pin");
    let top = 0;
    let range = 1;
    let height = 1;
    let screen = 1;
    const measure = () => {
      top = root.getBoundingClientRect().top + window.scrollY;
      height = root.offsetHeight;
      screen = pin?.offsetHeight ?? window.innerHeight;
      range = Math.max(1, height - screen);
    };
    const read = () => (window.scrollY - top) / range;
    measure();
    let p = poster ? 0 : read();
    const pacer = new Pacer(
      { duration: scenario.duration, rests: scenario.rests },
      poster ? 0 : clamp(p),
    );
    /** The page's hold on the story: how far it may lead, and where it should catch up to. */
    const follow = () => {
      const scrolled = window.scrollY - top;
      pacer.limit = ceiling(scrolled, range, screen);
      pacer.page = pageAt(scrolled, range, screen);
      pacer.screens = range / screen;
    };
    if (!poster) follow();
    let lastDir: Direction | 0 = 0;
    const onScroll = () => {
      p = read();
      if (!poster) follow();
      // Out of sight entirely: nobody sees the rest of the story, so it is simply over.
      if (window.scrollY >= top + height) pacer.jump(1);
      stage.requestRender();
    };
    const onResize = () => {
      measure();
      onScroll();
    };
    const unlisten = poster
      ? () => undefined
      : listen((dir) => {
          lastDir = dir;
          pacer.input(dir);
          stage.requestRender();
        });
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onResize);
    const resizeObserver =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(onResize);
    resizeObserver?.observe(root);

    const shot = makeShot();
    const frame: StoryFrame = { q: 0, t: 0, clock: 0, shot };
    const focus = new Vector3(Infinity, 0, 0);
    let focusRadius = 0;
    let lastNow = 0;
    let pacing = false;
    let snap = true;
    /** Look-development: a fixed camera from debug("cam=x,y,z,lx,ly,lz,fov"). */
    let override: number[] | null = null;
    let fogOverride = false;

    const apply = (q: number, dt: number, clock: number) => {
      const t = timeAt(q, timeline, beats);
      roverAt(plan, t, state);
      let carried = rover.update(state, plan, t, dt);
      if (snap) {
        rover.settle();
        carried = rover.update(state, plan, t, 0);
        snap = false;
      }
      syncPlants(t, carried);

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
      if (uniforms.uSize)
        uniforms.uSize.value = glowBase * (0.6 + 3.4 * smooth(12, 110, shot.radius));
      survey.set(
        surveyAt(q, beats),
        state.z + ROW_SPACING / 2,
        state.x,
        state.z,
        surveyRadiusAt(q, beats),
      );
      if (fog && !fogOverride) fog.density = fogBase * hazeAt(q, beats);

      // The shadow map follows the subject, re-aimed only when it has drifted.
      const drift = focus.distanceTo(shot.focus);
      if (
        drift > shot.radius * 0.06 ||
        Math.abs(Math.log(shot.radius / (focusRadius || 1))) > 0.08
      ) {
        focus.copy(shot.focus);
        focusRadius = shot.radius;
        stage.setShadowFocus(focus, focusRadius);
      }
      frame.q = q;
      frame.t = t;
      frame.clock = CLOCK0 + clock;
      actions.frame?.(ctx, frame);
      hud(q, t);
    };

    stage.onFrame((_dt, clock) => {
      const now = performance.now();
      const elapsed = lastNow ? (now - lastNow) / 1000 : 0;
      const dt = Math.min(elapsed, 0.1);
      lastNow = now;
      // Outside the pinned stretch the story finishes (or rewinds) itself, at the same pace.
      pacer.auto = p >= AUTO_END && pacer.q < 1 ? 1 : p <= 0 && lastDir < 0 && pacer.q > 0 ? -1 : 0;
      // The pace holds in wall time down to 4 fps on a slow GPU; the first frame after the
      // stage sat idle steps one frame's worth, so a story never jumps on its first frame.
      pacer.step(Math.min(elapsed, pacing ? 0.25 : 1 / 60));
      pacing = pacer.moving;
      if (pacing) stage.requestRender();
      apply(pacer.q, dt, clock);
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

    const jump = (q: number, scroll = true) => {
      pacer.jump(q);
      snap = true;
      // To where the page puts that story progress (pageAt), so it does not set off a catch-up.
      const at = clamp(q) * Math.max(1, range - FINISH * screen);
      if (scroll) window.scrollTo({ top: top + at, behavior: "instant" });
      p = read();
      follow();
      stage.renderNow();
    };

    const labScene: LabScene = {
      ready: stage.ready,
      setPaused: (paused) => stage.setPaused(paused),
      fps: () => stage.fps(),
      progress: () => pacer.q,
      debug(command) {
        const [key, value] = command.split("=");
        if (key === "p") jump(Number(value));
        // The story alone, with the page left where it is (pacing captures).
        if (key === "q") jump(Number(value), false);
        if (key === "fog" && fog) {
          fogOverride = value !== "";
          fog.density = fogOverride ? Number(value) : fogBase;
          stage.renderNow();
        }
        if (key === "cam") {
          override = value ? value.split(",").map(Number) : null;
          stage.renderNow();
        }
        if (key === "stop") unlisten();
      },
    };
    return labScene;
  };
}
