import load from "@mujoco/mujoco";
import type { Mujoco } from "./engine";

/** Load the MuJoCo WASM module (Apache-2.0). In the app, pass the .wasm URL Vite emitted. */
export async function loadMujoco(wasmUrl?: string): Promise<Mujoco> {
  const mj = await load(wasmUrl ? { locateFile: () => wasmUrl } : undefined);
  // The module's generated types are wider than the engine needs; it satisfies Mujoco.
  return mj as unknown as Mujoco;
}
