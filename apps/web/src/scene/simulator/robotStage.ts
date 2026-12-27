import * as T from "three";
import type { Cutaway } from "../cutaway";
import { roomModel } from "./roomModel";
import { physics, robotRun, type Frame, type Vec3 } from "./robots";

/**
 * Draws a robot run inside the Simulator layer: the robot itself, its planned path and a
 * marker per miss. Reads the run store; the physics runs in its own worker.
 */
export function robotStage(
  parent: T.Group,
  invalidate: () => void,
  focus: (at: Vec3) => void,
  cutaway?: Cutaway,
  /** Where a run has moved the place's own objects to, or nothing to put them back. */
  carry?: (bodies: Frame["bodies"]) => void,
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
    const { snapshot, scene } = robotRun.getState();
    const shell = (snapshot?.scene ?? scene)?.shell;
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
    if (robot) release(robot);
    robot = undefined;
    if (!run || !name) return sync();
    const engine = await physics();
    const model = await engine?.robotModel(name).catch(() => undefined);
    if (!model) return;
    if (robotRun.getState().run !== run) return release(model);
    robot = model;
    root.add(robot);
    pose();
    sync();
  }
  /** Put the robot where the frame on show has it. */
  function pose() {
    const { frames, at } = robotRun.getState();
    const bodies = frames[Math.round(at)]?.bodies ?? [];
    const loose: Frame["bodies"] = [];
    for (const body of bodies) {
      const part = robot?.children.find((c) => c.name === body.id);
      if (part) {
        part.position.fromArray(body.pos);
        part.quaternion.fromArray(body.quat);
      } else if (!body.id.startsWith("robot")) loose.push(body);
    }
    if (loose.length) carry?.(loose);
  }
  const off = robotRun.subscribe((state, before) => {
    if ((state.snapshot?.scene ?? state.scene) !== (before.snapshot?.scene ?? before.scene))
      drawRoom();
    if (state.snapshot !== before.snapshot) carry?.([]);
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
      return phase === "from" || phase === "object" || phase === "to";
    },
    dispose() {
      off();
      if (robot) release(robot);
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

function release(model: T.Group) {
  model.removeFromParent();
  model.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    const mesh = node as T.Mesh<T.BufferGeometry, T.Material>;
    mesh.geometry.dispose();
    mesh.material.dispose();
  });
}
