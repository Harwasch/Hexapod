import * as T from "three";
import type { Cutaway } from "../cutaway";
import { roomModel } from "./roomModel";
import { physics, robotRun, type Vec3 } from "./robots";

/**
 * Draws a robot run inside the Simulator layer: the robot itself, its planned path and a
 * marker per miss. Reads the run store; the physics runs in its own worker.
 */
export function robotStage(
  parent: T.Group,
  invalidate: () => void,
  focus: (at: Vec3) => void,
  cutaway?: Cutaway,
) {
  const root = new T.Group();
  root.name = "robot-run";
  // Joins the layer only while there is a run to show, so the layer's children stay its objects.
  function sync() {
    if (root.children.length && !root.parent) parent.add(root);
    else if (!root.children.length) root.removeFromParent();
    invalidate();
  }
  const missMaterial = new T.MeshBasicMaterial({ color: 0xff8581, depthTest: false });
  const missShape = new T.SphereGeometry(0.06, 12, 8);
  const pathMaterial = new T.LineBasicMaterial({ color: 0x74abff, depthTest: false });
  let robot: T.Group | undefined;
  let path: T.Line | undefined;
  const markers: T.Mesh[] = [];
  // A place whose building the agent hasn't modelled shows the solids the robot drives among, in plain clay:
  // otherwise its Simulator is empty and there is no floor to tap.
  let room: T.Mesh<T.BufferGeometry, T.Material> | undefined;
  let modelled = false;
  function drawRoom() {
    room?.removeFromParent();
    room?.geometry.dispose();
    room?.material.dispose();
    room = undefined;
    const shell = robotRun.getState().scene?.shell;
    if (modelled || !shell?.length) return;
    room = roomModel(shell);
    cutaway?.apply(room.material);
    root.add(room);
  }

  function clearMarkers() {
    for (const m of markers.splice(0)) m.removeFromParent();
  }
  async function attach() {
    const { run, robot: name } = robotRun.getState();
    robot?.removeFromParent();
    robot = undefined;
    if (!run || !name) return sync();
    const engine = await physics();
    if (!engine || robotRun.getState().run !== run) return;
    robot = engine.robotModel(name);
    root.add(robot);
    pose();
    sync();
  }
  /** Put the robot where the frame on show has it. */
  function pose() {
    const { frames, at } = robotRun.getState();
    const body = frames[Math.round(at)]?.bodies.find((b) => b.id === "robot");
    if (!body || !robot) return;
    robot.position.fromArray(body.pos);
    robot.quaternion.fromArray(body.quat);
  }
  const off = robotRun.subscribe((state, before) => {
    if (state.scene !== before.scene) drawRoom();
    if (state.run !== before.run) void attach();
    if (state.at !== before.at || state.frames !== before.frames) pose();
    if (state.path !== before.path) {
      path?.removeFromParent();
      path?.geometry.dispose();
      path = undefined;
      if (state.path.length > 1) {
        path = new T.Line(
          new T.BufferGeometry().setFromPoints(state.path.map((p) => new T.Vector3(...p))),
          pathMaterial,
        );
        path.renderOrder = 10;
        root.add(path);
      }
    }
    if (state.misses !== before.misses) {
      clearMarkers();
      for (const miss of state.misses) {
        const marker = new T.Mesh(missShape, missMaterial);
        marker.position.fromArray(miss.at);
        marker.renderOrder = 11;
        markers.push(marker);
        root.add(marker);
      }
    }
    if (state.focus && state.focus !== before.focus) focus(state.focus);
    sync();
  });
  drawRoom();
  sync();
  return {
    room: () => room,
    /** Whether the layer draws a building of its own. */
    building(own: boolean) {
      if (own === modelled) return;
      modelled = own;
      drawRoom();
      sync();
    },
    /** Stage clicks go to spot picking while the card asks for a start or goal. */
    picking: () => {
      const phase = robotRun.getState().phase;
      return phase === "from" || phase === "to";
    },
    dispose() {
      off();
      clearMarkers();
      path?.geometry.dispose();
      room?.geometry.dispose();
      room?.material.dispose();
      root.removeFromParent();
      missMaterial.dispose();
      missShape.dispose();
      pathMaterial.dispose();
    },
  };
}
