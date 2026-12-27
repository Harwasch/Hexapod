import * as T from "three";
import { physics, robotRun, type Vec3 } from "./robots";

/**
 * Draws a robot run inside the Simulator layer: the robot itself, its planned path and a
 * marker per miss. Reads the run store; the physics runs in its own worker.
 */
export function robotStage(parent: T.Group, invalidate: () => void, focus: (at: Vec3) => void) {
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
  let unsubscribe: (() => void) | undefined;
  const markers: T.Mesh[] = [];

  function clearMarkers() {
    for (const m of markers.splice(0)) m.removeFromParent();
  }
  async function attach() {
    const { run, robot: name } = robotRun.getState();
    unsubscribe?.();
    unsubscribe = undefined;
    robot?.removeFromParent();
    robot = undefined;
    if (!run || !name) return sync();
    const engine = await physics();
    if (!engine || robotRun.getState().run !== run) return;
    robot = engine.robotModel(name);
    root.add(robot);
    sync();
    unsubscribe = run.subscribe((update) => {
      if (!("frame" in update) || !robot) return;
      const body = update.frame.bodies.find((b) => b.id === "robot");
      if (!body) return;
      robot.position.fromArray(body.pos);
      robot.quaternion.fromArray(body.quat);
      invalidate();
    });
  }
  const off = robotRun.subscribe((state, before) => {
    if (state.run !== before.run) void attach();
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
  return {
    /** Stage clicks go to spot picking while the card asks for a start or goal. */
    picking: () => {
      const phase = robotRun.getState().phase;
      return phase === "from" || phase === "to";
    },
    dispose() {
      off();
      unsubscribe?.();
      clearMarkers();
      path?.geometry.dispose();
      root.removeFromParent();
      missMaterial.dispose();
      missShape.dispose();
      pathMaterial.dispose();
    },
  };
}
