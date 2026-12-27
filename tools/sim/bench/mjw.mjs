import load from "@mujoco/mujoco";
import fs from "fs";
const mj = await load();
for (const f of process.argv.slice(2)) {
  const t0 = performance.now();
  const m = mj.MjModel.from_xml_string(fs.readFileSync(f, "utf8"));
  const d = new mj.MjData(m);
  const prep = (performance.now() - t0) / 1000;
  const secs = 5,
    n = secs / 0.002,
    ctrl = d.ctrl;
  const t1 = performance.now();
  for (let i = 0; i < n; i++) {
    if (i * 0.002 > 0.5) for (let k = 0; k < ctrl.length; k++) ctrl[k] = 1 / 0.12;
    mj.mj_step(m, d);
  }
  const wall = (performance.now() - t1) / 1000;
  console.info(
    JSON.stringify({
      file: f,
      engine: "mujoco-wasm 4.2 single-thread",
      load_s: +prep.toFixed(2),
      realtime_x: +(secs / wall).toFixed(1),
      geoms: m.ngeom,
      x_end: +d.qpos[0].toFixed(2),
    }),
  );
  d.delete();
  m.delete();
}
