/**
 * Dev harness for the lab world (not in the production build): /lab/dev/world.html
 *
 *   ?shot=aerial|slope|ground|toward-sun   camera preset (default aerial)
 *   ?tier=high|mid|low                     forced tier
 *   ?t=4                                   wind clock for the still (seconds)
 *   ?live                                  keep the loop running (wind moves)
 *   ?fog=0.0009                            fog density override (look-development)
 *
 * Renders one deterministic still and sets window.__labReady once it is on screen.
 */
import { FogExp2, Vector3 } from "three";
import { SUN_DIR } from "../world/atmosphere";
import { makePlan } from "../world/plan";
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

async function main() {
  const params = new URLSearchParams(location.search);
  const canvas = document.querySelector<HTMLCanvasElement>("#stage");
  if (!canvas) throw new Error("no canvas");
  const started = performance.now();
  const stage = await createStage({ canvas });
  const world = await buildWorld(stage, makePlan());
  const built = performance.now() - started;

  const shot = shotFor(params.get("shot") ?? "aerial", world);
  const { camera } = stage;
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
  await stage.ready;
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const info = stage.renderer.info;
  window.__labInfo = {
    tier: stage.tier,
    buildMs: Math.round(built),
    triangles: info.render.triangles,
    calls: info.render.calls,
    programs: info.programs?.length ?? 0,
  };
  console.info("lab world", JSON.stringify(window.__labInfo));
  window.__labReady = true;
}

main().catch((error: unknown) => {
  console.error(error);
});
