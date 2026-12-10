/**
 * The restoration hero's 3D chunk: the story engine with the restoration scenario, plus its
 * one custom action, the robot's status light seen from the air over the descent.
 */
import { buildBeacon } from "../engine/beacon";
import { beaconAt } from "../engine/rig";
import { story } from "../engine/story";
import { smooth } from "../world/noise";
import { restoration } from "./restoration";

/** Above the hexapod's back, in robot space (rover.ts). */
const MAST_HEAD = { x: -0.24, y: 0.8, z: 0.1 };

const beacon = buildBeacon(MAST_HEAD);

export const mount = story(restoration, {
  setup({ rover }) {
    rover.object.add(beacon.object);
  },
  frame({ rover }, { q, clock, shot }) {
    beacon.set(
      beaconAt(q, restoration.beats) * smooth(10, 30, shot.pos.distanceTo(rover.object.position)),
      clock,
    );
  },
});
