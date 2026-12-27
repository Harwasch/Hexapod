import R from "@dimforge/rapier3d-compat";
import fs from "fs";
await R.init();
const V = new Float32Array(fs.readFileSync("V.bin").buffer.slice(0));
const F = new Uint32Array(fs.readFileSync("F.bin").buffer.slice(0));
const n = 201;
const hAt = (x, y) => {
  // truth: bilinear on grid (z-up data)
  const fx = (x + 8) / 0.08,
    fy = (y + 8) / 0.08;
  const i = Math.min(n - 2, Math.max(0, Math.floor(fx))),
    j = Math.min(n - 2, Math.max(0, Math.floor(fy)));
  const u = fx - i,
    v = fy - j,
    z = (a, b) => V[(b * n + a) * 3 + 2];
  return (
    (1 - u) * (1 - v) * z(i, j) +
    u * (1 - v) * z(i + 1, j) +
    (1 - u) * v * z(i, j + 1) +
    u * v * z(i + 1, j + 1)
  );
};
function run(kind, sx, sy, yaw, secs) {
  const t0 = performance.now();
  const w = new R.World({ x: 0, y: 0, z: -9.81 });
  w.timestep = 1 / 240;
  const ground = w.createRigidBody(R.RigidBodyDesc.fixed());
  if (kind === "trimesh") w.createCollider(R.ColliderDesc.trimesh(V, F).setFriction(1), ground);
  else {
    // heightfield: rapier is y-up by convention; rotate so its y is our z
    const hs = new Float32Array(n * n);
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) hs[i * n + j] = V[(i * n + j) * 3 + 2]; // rows=x? fill col-major
    const q = { x: Math.SQRT1_2, y: 0, z: 0, w: Math.SQRT1_2 }; // +90 about x: y->z
    const hf = new Float32Array(n * n);
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) hf[c * n + r] = V[(c * n + r) * 3 + 2]; // placeholder
    w.createCollider(
      R.ColliderDesc.heightfield(n - 1, n - 1, hs, { x: 16, y: 1, z: 16 })
        .setRotation(q)
        .setFriction(1),
      ground,
    );
  }
  const prep = (performance.now() - t0) / 1000;
  const z0 = hAt(sx, sy) + 0.25,
    cy = Math.cos(yaw / 2),
    syw = Math.sin(yaw / 2);
  const rot = { x: 0, y: 0, z: syw, w: cy };
  const body = w.createRigidBody(
    R.RigidBodyDesc.dynamic().setTranslation(sx, sy, z0).setRotation(rot).setCanSleep(false),
  );
  w.createCollider(R.ColliderDesc.cuboid(0.3, 0.225, 0.075).setMass(25), body);
  const joints = [];
  for (const [ax, ay] of [
    [1, 1],
    [1, -1],
    [-1, 1],
    [-1, -1],
  ]) {
    const lx = ax * 0.22,
      ly = ay * 0.27,
      lz = -0.06;
    const c = Math.cos(yaw),
      s = Math.sin(yaw);
    const wb = w.createRigidBody(
      R.RigidBodyDesc.dynamic()
        .setTranslation(sx + c * lx - s * ly, sy + s * lx + c * ly, z0 + lz)
        .setRotation(rot)
        .setCanSleep(false),
    );
    // rapier cylinder axis is local y: matches wheel axle along body y
    w.createCollider(R.ColliderDesc.cylinder(0.04, 0.12).setMass(1.5).setFriction(1), wb);
    const jd = R.JointData.revolute(
      { x: lx, y: ly, z: lz },
      { x: 0, y: 0, z: 0 },
      { x: 0, y: 1, z: 0 },
    );
    const j = w.createImpulseJoint(jd, body, wb, true);
    joints.push(j);
  }
  const dt = w.timestep,
    steps = Math.round(secs / dt);
  let clear = 1e9,
    tilt = 0;
  const zs = [];
  const t1 = performance.now();
  for (let i = 0; i < steps; i++) {
    const on = i * dt > 1;
    for (const j of joints) j.configureMotorVelocity(on ? 1 / 0.12 : 0, 2000);
    w.step();
    if (i % 5 === 0) {
      const p = body.translation(),
        r = body.rotation();
      const upz = 1 - 2 * (r.x * r.x + r.y * r.y);
      tilt = Math.max(tilt, (Math.acos(Math.max(-1, Math.min(1, upz))) * 180) / Math.PI);
      clear = Math.min(
        clear,
        p.z - hAt(Math.max(-7.99, Math.min(7.99, p.x)), Math.max(-7.99, Math.min(7.99, p.y))),
      );
      if (i * dt < 0.9) zs.push(p.z);
    }
  }
  const wall = (performance.now() - t1) / 1000,
    p = body.translation();
  const rest = zs.slice(zs.length >> 1),
    dz = rest.slice(1).map((z, i) => z - rest[i]);
  const m = dz.reduce((a, b) => a + b, 0) / dz.length;
  const sd = Math.sqrt(dz.reduce((a, b) => a + (b - m) ** 2, 0) / dz.length);
  return {
    env: "rapier-" + kind,
    prep_s: +prep.toFixed(2),
    realtime_x: +(secs / wall).toFixed(1),
    moved_m: +Math.hypot(p.x - sx, p.y - sy).toFixed(2),
    min_clearance_cm: +(clear * 100).toFixed(1),
    max_tilt_deg: +tilt.toFixed(1),
    rest_jitter_mm: +(sd * 1000).toFixed(2),
  };
}
for (const kind of process.argv.slice(2))
  for (const [route, x, y, yaw] of [
    ["ramp 20deg", -2.5, -3, 0],
    ["curb 6cm", 0, 0.5, Math.PI / 2],
  ])
    console.info(JSON.stringify({ ...run(kind, x, y, yaw, 7), route }));
