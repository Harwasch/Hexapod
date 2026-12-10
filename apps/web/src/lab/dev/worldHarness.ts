/**
 * Dev harness for the lab world (not in the production build): /lab/dev/world.html
 *
 *   ?shot=aerial|slope|ground|toward-sun   camera preset (default aerial)
 *   ?tier=high|mid|low                     forced tier
 *   ?t=4                                   wind clock for the still (seconds)
 *   ?live                                  keep the loop running (wind moves)
 *   ?fog=0.0009                            fog density override (look-development)
 *   ?rover=<sim t>&cam=side|hero|bin|chase|grip|broom the rover and pins at sim time t, under the stage
 *                                          light (cam picks the framing; default side)
 *
 * Renders one deterministic still and sets window.__labReady once it is on screen.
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

/** Rover framings around its position p and heading h (body +x forward, +z right). */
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
    case "hero":
      return { eye: at(2.6, -2.2, 0.9), target: at(-0.05, 0, 0.5), fov: 34, focus, radius: 5 };
    case "bin":
      return { eye: at(-1.9, -1.6, 1.7), target: at(-0.3, 0, 0.6), fov: 36, focus, radius: 5 };
    case "grip":
      return {
        eye: grasp
          .clone()
          .addScaledVector(right, 1.5)
          .addScaledVector(fwd, 0.6)
          .setY(grasp.y + 0.55),
        target: grasp.clone().setY(grasp.y - 0.3),
        fov: 42,
        focus,
        radius: 5,
      };
    case "broom":
      return {
        eye: plant
          .clone()
          .addScaledVector(right, -1.5)
          .addScaledVector(fwd, -0.9)
          .setY(plant.y + 0.9),
        target: plant.clone().setY(plant.y + 0.45),
        fov: 40,
        focus: plant.clone(),
        radius: 5,
      };
    case "chase":
      return { eye: at(-3.6, 1.2, 2.0), target: at(0.8, 0, 0.4), fov: 38, focus, radius: 6 };
    default:
      return { eye: at(0.3, -4.4, 1.4), target: at(0, -0.5, 0.55), fov: 38, focus, radius: 5 };
  }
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
  if (params.has("rover")) shot = placeRover(stage.scene, plan, world, Number(params.get("rover")));
  const { camera } = stage;
  if (camera.aspect < 0.8 && params.has("rover")) shot.fov *= 1.5;
  camera.fov = shot.fov;
  camera.position.copy(shot.eye);
  camera.lookAt(shot.target);
  camera.updateProjectionMatrix();
  stage.setShadowFocus(shot.focus, shot.radius);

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

function placeRover(scene: Scene, plan: Plan, world: LabWorld, t: number): Shot {
  const tier = new URLSearchParams(location.search).get("tier");
  const rover = buildRover(tier === "low" || tier === "mid" ? tier : "high");
  const pins = buildPins(plan, tier === "low" || tier === "mid" ? tier : "high");
  scene.add(rover.object, pins.object);
  const state = {} as RoverState;
  roverAt(plan, t, state);
  rover.update(state, plan, t, 0);
  rover.settle();
  const carried = rover.update(state, plan, t, 0);
  pins.update(t, t);
  const pulled = pulledBy(plan, t);
  plan.targets.forEach((target, i) => {
    if (target.pulledAt <= t && i !== carried?.target) world.broom.hide(i);
  });
  if (carried) world.broom.place(carried.target, carried.root, carried.scale, carried.lean);
  world.broom.commit();
  const p = rover.object.position.clone();
  const cam = new URLSearchParams(location.search).get("cam") ?? "side";
  window.__labInfo = { pulled };
  const grasp = new Vector3();
  rover.object.getObjectByName("grasp")?.getWorldPosition(grasp);
  // The next plant still in the ground ahead of the rover.
  const ahead = plan.targets.find((target) => target.pulledAt > t + 3 && target.x > p.x + 1.5);
  const plant = ahead ? new Vector3(ahead.x, ahead.y, ahead.z) : p.clone();
  return roverShot(cam, p, state.heading, grasp, plant);
}

main().catch((error: unknown) => {
  console.error(error);
});
