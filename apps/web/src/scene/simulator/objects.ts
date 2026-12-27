import * as T from "three";
import type { Offset } from "./pose";

/** One Simulator object as the sandbox has it now: the saved version plus unsaved edits. */
export interface SimObject {
  id: string;
  /** Rigid transform on top of the object as built ([x,y,z,qx,qy,qz,qw]); null = as built. */
  offset: Offset | null;
  /** At run start, delta × owner offset. For matching parts or current version-zero replacements. */
  liveOffset?: Offset;
  hidden: boolean;
  version: number;
  /** Triangles in the object's as-built frame (offset not applied). */
  positions: Float32Array;
  indices: Uint32Array;
}

/** Scene frame: three.js Y up, metres (ARKit world units). */
export const frame = { up: [0, 1, 0] as const, metresPerUnit: 1 };

type Source = () => SimObject[];
let source: Source | undefined;

/** The Agent model layer registers while mounted; returns the unregister call. */
export function provide(next: Source) {
  source = next;
  return () => {
    if (source === next) source = undefined;
  };
}

/** Read-only snapshot for physics; empty when no Simulator layer is mounted. */
export function simulatorObjects(): SimObject[] {
  return source?.() ?? [];
}

/** Flattens a node's meshes into triangles in the node's own frame. */
export function triangles(node: T.Object3D) {
  const positions: number[] = [];
  const indices: number[] = [];
  const inverse = new T.Matrix4();
  const local = new T.Matrix4();
  const v = new T.Vector3();
  node.updateMatrixWorld(true);
  inverse.copy(node.matrixWorld).invert();
  node.traverse((child) => {
    if (!(child instanceof T.Mesh)) return;
    const geometry = child.geometry as T.BufferGeometry;
    const position = geometry.getAttribute("position");
    if (!position) return;
    local.multiplyMatrices(inverse, child.matrixWorld);
    const base = positions.length / 3;
    for (let i = 0; i < position.count; i++) {
      v.fromBufferAttribute(position, i).applyMatrix4(local);
      positions.push(v.x, v.y, v.z);
    }
    const index = geometry.getIndex();
    if (index) for (let i = 0; i < index.count; i++) indices.push(base + index.getX(i));
    else for (let i = 0; i < position.count; i++) indices.push(base + i);
  });
  return { positions: new Float32Array(positions), indices: new Uint32Array(indices) };
}
