/**
 * Dev harness for the lab world (not in the production build): /lab/dev/world.html
 *
 *   ?shot=aerial|slope|ground|toward-sun   camera preset (default aerial)
 *   ?tier=high|mid|low                     forced tier
 *   ?t=4                                   wind clock for the still (seconds)
 *   ?live                                  keep the loop running (wind moves)
 *   ?fog=0.0009                            fog density override (look-development)
 *   ?rover=<sim t>&cam=side|three|hero|bin|chase|grip|broom|slope|top|page0|page1
 *                                          the hexapod and pins at sim time t, under the stage
 *                                          light (cam picks the framing; default side)
 *
 * Renders one deterministic still and sets window.__labReady once it is on screen. In rover
 * mode `window.__labRover(t, cam, dt?)` re-poses and re-renders for frame sequences (with `dt`
 * the arm's springs step from the previous frame instead of settling).
 */
import { FogExp2, Vector3, type Scene } from "three";
import { SUN_DIR } from "../world/atmosphere";
import { buildPins } from "../world/pins";
import { makePlan, pulledBy, roverAt, type Plan, type RoverState } from "../world/plan";
import { buildRover } from "../world/rover";
import { createStage } from "../world/stage";
import { buildWorld, type LabWorld } from "../world/world";

declare global {
  interface Window {
    __labReady?: boolean;
    __labInfo?: Record<string, unknown>;
    __labRover?: (t: number, cam: string, dt?: number) => Promise<void>;
  }
}

interface Shot {
  eye: Vector3;
  target: Vector3;
  fov: number;
  focus: Vector3;
  radius: number;
}

function shotFor(name: string, world: LabWorld): Shot {
  const g = (x: number, z: number) => world.groundHeight(x, z);
  switch (name) {
    case "slope":
      return {
        eye: new Vector3(-98, g(-98, 98) + 24, 98),
        target: new Vector3(-18, g(-18, 12) + 2, 12),
        fov: 42,
        focus: new Vector3(-30, g(-30, 30), 30),
        radius: 75,
      };
    case "ground":
      return {
        eye: new Vector3(-14, g(-14, 57.5) + 1.35, 57.5),
        target: new Vector3(-40, g(-40, 50.5) + 0.7, 50.5),
        fov: 46,
        focus: new Vector3(-36, g(-36, 50), 50),
        radius: 32,
      };
    case "toward-sun": {
      const eye = new Vector3(-50, g(-50, 56) + 1.15, 56);
      const look = new Vector3(SUN_DIR.x, 0, SUN_DIR.z).normalize().multiplyScalar(30);
      return {
        eye,
        target: eye
          .clone()
          .add(look)
          .setY(eye.y + 3.2),
        fov: 52,
        focus: new Vector3(-24, g(-24, 56), 56),
        radius: 48,
      };
    }
    default:
      return {
        eye: new Vector3(60, 178, 238),
        target: new Vector3(0, 14, -6),
        fov: 38,
        focus: new Vector3(0, 14, 0),
        radius: 100,
      };
  }
}

/** Hexapod framings around its position p and heading h (body +x forward, +z right, downhill). */
function roverShot(cam: string, p: Vector3, heading: number, grasp: Vector3, plant: Vector3): Shot {
  const fwd = new Vector3(Math.cos(heading), 0, -Math.sin(heading));
  const right = new Vector3(Math.sin(heading), 0, Math.cos(heading));
  const at = (f: number, r: number, y: number) =>
    p
      .clone()
      .addScaledVector(fwd, f)
      .addScaledVector(right, r)
      .setY(p.y + y);
  const focus = p.clone();
  switch (cam) {
    case "three":
      return { eye: at(1.45, 1.25, 0.72), target: at(0.05, 0, 0.26), fov: 36, focus, radius: 3 };
    case "hero":
      return { eye: at(1.25, 0.95, 0.34), target: at(0, 0, 0.3), fov: 34, focus, radius: 3 };
    case "bin":
      return { eye: at(-1.1, -0.85, 0.95), target: at(-0.05, 0, 0.28), fov: 36, focus, radius: 3 };
    case "grip":
      return {
        eye: grasp
          .clone()
          .addScaledVector(right, 0.95)
          .addScaledVector(fwd, 0.35)
          .setY(grasp.y + 0.3),
        target: grasp.clone().setY(grasp.y - 0.05),
        fov: 40,
        focus,
        radius: 3,
      };
    case "broom":
      return {
        eye: plant
          .clone()
          .addScaledVector(right, 1.3)
          .addScaledVector(fwd, -0.4)
          .setY(plant.y + 0.75),
        target: plant
          .clone()
          .addScaledVector(fwd, -0.4)
          .setY(plant.y + 0.3),
        fov: 40,
        focus: plant.clone(),
        radius: 3,
      };
    case "chase":
      return { eye: at(-2.0, 0.7, 1.0), target: at(0.5, 0, 0.22), fov: 36, focus, radius: 4 };
    case "slope":
      return { eye: at(0.2, 4.6, 1.5), target: at(0.2, 0, 0.3), fov: 34, focus, radius: 6 };
    case "top":
      return { eye: at(-1.2, 2.2, 6.5), target: at(0.4, -0.6, 0), fov: 40, focus, radius: 6 };
    // The hillside chase, rescaled for the hexapod: start (front three-quarter) and end (rear).
    case "page0":
      return {
        eye: pageEye(p, fwd, right, 0.6, 2.9, 0.82),
        target: at(0.3, 0, 0.36),
        fov: 32,
        focus,
        radius: 5,
      };
    case "page1":
      return {
        eye: pageEye(p, fwd, right, 2.2, 3.4, 0.95),
        target: at(-0.06, 0, 0.4),
        fov: 29,
        focus,
        radius: 5,
      };
    default:
      return { eye: at(0.1, 1.9, 0.5), target: at(0.05, 0, 0.27), fov: 36, focus, radius: 3 };
  }
}

function pageEye(p: Vector3, fwd: Vector3, right: Vector3, az: number, dist: number, h: number) {
  return p
    .clone()
    .addScaledVector(fwd, Math.cos(az) * dist)
    .addScaledVector(right, Math.sin(az) * dist)
    .setY(p.y + h);
}

async function main() {
  const params = new URLSearchParams(location.search);
  const canvas = document.querySelector<HTMLCanvasElement>("#stage");
  if (!canvas) throw new Error("no canvas");
  const started = performance.now();
  const stage = await createStage({ canvas });
  const plan = makePlan();
  const world = await buildWorld(stage, plan);
  const built = performance.now() - started;

  let shot = shotFor(params.get("shot") ?? "aerial", world);
  const { camera } = stage;
  const aim = (s: Shot) => {
    if (camera.aspect < 0.8 && params.has("rover")) s.fov *= 1.5;
    camera.fov = s.fov;
    camera.position.copy(s.eye);
    camera.lookAt(s.target);
    camera.updateProjectionMatrix();
    stage.setShadowFocus(s.focus, s.radius);
  };
  if (params.has("rover")) {
    const place = roverRig(stage.scene, plan, world);
    shot = place(Number(params.get("rover")), params.get("cam") ?? "side");
    window.__labRover = async (t, cam, dt) => {
      aim(place(t, cam, dt));
      world.update(t0 + t);
      stage.requestRender();
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    };
  }
  aim(shot);

  const fog = stage.scene.fog;
  if (params.has("fog") && fog instanceof FogExp2) fog.density = Number(params.get("fog"));
  const t0 = Number(params.get("t") ?? 4);
  stage.onFrame((_dt, clock) => world.update(t0 + clock));
  world.update(t0);
  if (!params.has("live")) stage.setPaused(true);
  stage.requestRender();
  await stage.present();
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const info = stage.renderer.info;
  window.__labInfo = {
    ...window.__labInfo,
    tier: stage.tier,
    buildMs: Math.round(built),
    triangles: info.render.triangles,
    calls: info.render.calls,
    programs: info.programs?.length ?? 0,
  };
  console.info("lab world", JSON.stringify(window.__labInfo));
  window.__labReady = true;
}

/** Adds the hexapod and pins; the returned function poses them at sim time t for a camera. */
function roverRig(scene: Scene, plan: Plan, world: LabWorld) {
  const tier = new URLSearchParams(location.search).get("tier");
  const t2 = tier === "low" || tier === "mid" ? tier : "high";
  const rover = buildRover(t2);
  const pins = buildPins(plan, t2);
  scene.add(rover.object, pins.object);
  const state = {} as RoverState;
  return (t: number, cam: string, dt?: number): Shot => {
    roverAt(plan, t, state);
    let carried = rover.update(state, plan, t, dt ?? 0);
    if (dt === undefined) {
      rover.settle();
      carried = rover.update(state, plan, t, 0);
    }
    pins.update(t, t);
    const pulled = pulledBy(plan, t);
    world.broom.reset();
    plan.targets.forEach((target, i) => {
      if (target.pulledAt <= t && i !== carried?.target) world.broom.hide(i);
    });
    if (carried) world.broom.place(carried.target, carried.root, carried.scale, carried.lean);
    world.broom.commit();
    const p = rover.object.position.clone();
    window.__labInfo = { ...window.__labInfo, pulled, t, phase: state.pull?.phase ?? null };
    const grasp = new Vector3();
    rover.object.getObjectByName("grasp")?.getWorldPosition(grasp);
    // The plant being pulled, or the next one still in the ground ahead.
    const current = state.pull ? plan.targets[state.pull.target] : undefined;
    const ahead =
      current ?? plan.targets.find((target) => target.pulledAt > t && target.row === state.row);
    const plant = ahead ? new Vector3(ahead.x, ahead.y, ahead.z) : p.clone();
    return roverShot(cam, p, state.heading, grasp, plant);
  };
}

main().catch((error: unknown) => {
  console.error(error);
});
