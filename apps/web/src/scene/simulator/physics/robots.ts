/**
 * Robots the Simulator can run. The floor cleaner is our own generic model: a 34 cm disc,
 * 3.5 kg, two drive wheels and two casters, a front bumper and four cliff sensors. It stands
 * for the class (robot vacuums and mops), not for any one product. Its geoms are in group 3
 * (ROBOT_GROUP) so scene rays can leave the robot out.
 */
import * as T from "three";
import stretch from "./stretch3/robot.json";

export type RobotName = "floor-cleaner" | "stretch-3";

/** Geom group of every robot geom; scene geoms stay in group 0. */
export const ROBOT_GROUP = 3;

export interface RobotSpec {
  name: RobotName;
  /** Footprint radius, m: the planner keeps this much clear of anything. */
  radius: number;
  /** Height of the top, m: things above it pass over. */
  height: number;
  /** Highest step it climbs, m. */
  step: number;
  maxSpeed: number;
  maxTurn: number;
  wheelRadius: number;
  wheelBase: number;
}

export const FLOOR_CLEANER: RobotSpec = {
  name: "floor-cleaner",
  radius: 0.17,
  height: 0.095,
  step: 0.02,
  maxSpeed: 0.3,
  maxTurn: 2.0,
  wheelRadius: 0.035,
  wheelBase: 0.235,
};

/**
 * Hello Robot's Stretch 3 as in MuJoCo Menagerie (Apache-2.0; tools/sim/scripts/stretch3.py says
 * what is changed): 24 kg, 1.41 m tall, two drive wheels and a caster, a lift, an arm that reaches
 * out to its right, a wrist and a gripper. The radius is of the circle it turns in, arm folded.
 */
export const STRETCH_3: RobotSpec = {
  name: "stretch-3",
  radius: 0.28,
  height: 1.41,
  step: 0.015,
  maxSpeed: 0.3,
  maxTurn: 1.0,
  wheelRadius: 0.05,
  wheelBase: 0.3407,
};

/** What the Simulator offers, in the order shown. */
export function robots() {
  return [
    {
      name: "floor-cleaner" as RobotName,
      label: "Floor cleaner",
      size: "34 cm",
      jobs: ["goto"] as const,
    },
    {
      name: "stretch-3" as RobotName,
      label: "Stretch 3",
      size: "141 cm tall",
      jobs: ["goto", "pick"] as const,
    },
  ];
}

export function spec(name: RobotName): RobotSpec {
  if (name === "floor-cleaner") return FLOOR_CLEANER;
  if (name === "stretch-3") return STRETCH_3;
  throw new Error(`Unknown robot ${String(name)}`);
}

export interface RobotParts {
  body: string;
  actuators: string;
  sensors: string;
  assets?: string;
  rest?: string;
  option?: { attributes: string; flags: string };
  /** Bodies that move against the robot's own, drawn one by one. */
  links: string[];
}

/** Stretch 3 has no bumper: it feels a hit as effort, so its whole body is the touch sensor. */
function stretchMjcf(at: [number, number, number], q: string): RobotParts {
  const cliff = [
    [0.03, 0.13],
    [0.03, -0.13],
    [-0.21, 0.13],
    [-0.21, -0.13],
  ]
    .map(([x, y], i) => `<site name="cliff${i}" pos="${x} ${y} 0.02" quat="0 1 0 0" size="0.005"/>`)
    .join("");
  return {
    body:
      `<body name="robot" pos="${at.join(" ")}" quat="${q}"><freejoint name="robot"/>` +
      `<site name="bumper" type="box" size="0.2 0.2 0.7" pos="-0.11 0 0.735"/>${cliff}` +
      `${stretch.body}</body>`,
    actuators: stretch.actuators,
    sensors: SENSORS,
    assets: stretch.assets,
    rest: stretch.rest,
    // What Menagerie runs it with, so the gripper holds without creeping.
    option: {
      attributes: 'impratio="100" cone="elliptic"',
      flags: '<flag multiccd="enable"/>',
    },
    links: stretch.links,
  };
}

/** The engine reads these five in this order, whatever the robot. */
const SENSORS =
  `<touch name="bumper" site="bumper"/>` +
  [0, 1, 2, 3].map((i) => `<rangefinder name="cliff${i}" site="cliff${i}"/>`).join("");

/** MJCF parts to add to a scene, the robot standing at `at` (physics frame) facing `yaw`. */
export function robotMjcf(name: RobotName, at: [number, number, number], yaw: number): RobotParts {
  const s = spec(name);
  const r = s.wheelRadius;
  const half = s.wheelBase / 2;
  const q = `${Math.cos(yaw / 2)} 0 0 ${Math.sin(yaw / 2)}`;
  if (name === "stretch-3") return stretchMjcf(at, q);
  const cliff = [
    [0.15, 0.06],
    [0.15, -0.06],
    [0.09, 0.13],
    [0.09, -0.13],
  ]
    .map(([x, y], i) => `<site name="cliff${i}" pos="${x} ${y} 0.02" quat="0 1 0 0" size="0.005"/>`)
    .join("");
  const body =
    `<body name="robot" pos="${at.join(" ")}" quat="${q}"><freejoint name="robot"/>` +
    // Shell: 3 kg, its bottom 1.2 cm above the floor.
    `<geom name="robot_shell" group="3" type="cylinder" size="${s.radius} 0.04" pos="0 0 0.052" mass="3.0" rgba=".92 .92 .9 1" friction="0.3 .005 .0001"/>` +
    // Bumper: the front half of the shell, a touch sensor's volume.
    `<site name="bumper" type="box" size="0.04 ${s.radius} 0.035" pos="${s.radius - 0.03} 0 0.052"/>` +
    cliff +
    ["l", "r"]
      .map(
        (side) =>
          `<body name="wheel_${side}" pos="0 ${side === "l" ? half : -half} ${r}">` +
          `<joint name="wheel_${side}" type="hinge" axis="0 1 0" damping="0.01"/>` +
          `<geom group="3" type="cylinder" size="${r} 0.01" quat="0.7071068 0.7071068 0 0" mass="0.2" friction="1.2 .005 .0001" rgba=".15 .15 .15 1"/></body>`,
      )
      .join("") +
    // Casters: low-friction balls front and back, 3 mm up, so the wheels carry the weight
    // (as a sprung wheel does) and the casters only stop it rocking.
    `<geom group="3" type="sphere" size="0.012" pos="0.12 0 0.015" mass="0.05" friction="0.02 .005 .0001"/>` +
    `<geom group="3" type="sphere" size="0.012" pos="-0.12 0 0.015" mass="0.05" friction="0.02 .005 .0001"/>` +
    `</body>`;
  const actuators = ["l", "r"]
    .map(
      (side) =>
        `<velocity name="drive_${side}" joint="wheel_${side}" kv="1.5" ctrlrange="${(-s.maxSpeed / r) * 1.2} ${(s.maxSpeed / r) * 1.2}" forcerange="-0.6 0.6"/>`,
    )
    .join("");
  return { body, actuators, sensors: SENSORS, links: [] };
}

/**
 * What the robot looks like in the scene (three.js, Y up). The robot's own body has its origin on
 * the floor; the parts that move against it are children named after their bodies ("robot/..."),
 * each placed on its own by the frames.
 */
export async function robotModel(name: RobotName): Promise<T.Group> {
  const group = new T.Group();
  group.name = `robot:${name}`;
  if (name === "stretch-3") {
    const [{ GLTFLoader }, { toCreasedNormals }, { default: url }] = await Promise.all([
      import("three/examples/jsm/loaders/GLTFLoader.js"),
      import("three/examples/jsm/utils/BufferGeometryUtils.js"),
      import("./stretch3/robot.glb?url"),
    ]);
    const { scene } = await new GLTFLoader().loadAsync(url);
    const bodies = new Map<string, T.Group>();
    scene.traverse((node) => {
      if (!(node instanceof T.Mesh)) return;
      const mesh = node as T.Mesh<T.BufferGeometry, T.MeshStandardMaterial>;
      // Named "<body>.<n>" by stretch3.py; the loader drops the dot.
      const link = stretch.links.find((l) => mesh.name.startsWith(l));
      const id = link ? `robot/${link}` : "robot";
      let body = bodies.get(id);
      if (!body) {
        bodies.set(id, (body = new T.Group()));
        body.name = id;
        group.add(body);
      }
      const drawn = new T.Mesh(toCreasedNormals(mesh.geometry, 0.6), mesh.material);
      mesh.geometry.dispose();
      body.add(drawn);
    });
    return group;
  }
  const s = spec(name);
  const whole = new T.Group();
  whole.name = "robot";
  const body = new T.Mesh(
    new T.CylinderGeometry(s.radius, s.radius, 0.08, 48),
    new T.MeshStandardMaterial({ color: 0xebebe6, roughness: 0.5 }),
  );
  body.position.y = 0.052;
  const top = new T.Mesh(
    new T.CylinderGeometry(0.05, 0.05, 0.012, 32),
    new T.MeshStandardMaterial({ color: 0x3a3f45, roughness: 0.4 }),
  );
  top.position.set(0.06, 0.098, 0);
  // A dark strip shows which way is front (+X, as in the physics body).
  const bumper = new T.Mesh(
    new T.CylinderGeometry(s.radius + 0.004, s.radius + 0.004, 0.03, 48, 1, true, 0, Math.PI),
    new T.MeshStandardMaterial({ color: 0x2b2b2b, roughness: 0.7, side: T.DoubleSide }),
  );
  bumper.position.y = 0.045;
  whole.add(body, top, bumper);
  return group.add(whole);
}
