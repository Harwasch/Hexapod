import type { Scenario } from "../engine/scenario";

/**
 * Restoration follow-up: invasive broom pulled on a California hillside, every pull pinned,
 * the swept swath mapped. The first use case on the story engine.
 */
const beats = { hold: 0.045, descend: 0.25, chase: 0.7, pull: 0.92 } as const;

export const restoration: Scenario = {
  poster: "hillside",
  headline: "Invasive plants, pulled by robot.",
  label: "Simulated pass over a hillside",
  story: { wide: "640svh", tall: "560svh" },
  duration: 12,
  // The opening aerial, the first frame beside the robot, the side-on pull, the finished map.
  rests: [0, beats.descend, 0.47, beats.pull, 1],
  beats,
  plan: "hillside-broom",
  plant: "broom",
  // Seven pulls into row 0 (sim 44.5 s): at the pace each 3.8 s pull plays in about half a
  // second, slow enough to watch the arm work.
  chaseUntilX: -42,
  camera: {
    // Wide morning aerial: swath below, sky above for the headline.
    opening: {
      pos: [
        [-52, -20],
        [84, 58],
        [392, 240],
      ],
      look: [
        [-4, -2],
        [30, 32],
        [-40, -30],
      ],
      fov: [21, 24.4],
      keep: 0.82,
    },
    // Higher and steeper, so the swath reads as a map.
    closing: {
      pos: [
        [-46, -25],
        [150, 160],
        [168, 153],
      ],
      look: [
        [7, 0],
        [12, 16],
        [0, -4],
      ],
      fov: [34, 26.5],
      keep: 0.86,
    },
  },
  // Warm white contours; the pins a warmer pink than the paint, a record of work, not candy.
  map: { ink: [1, 0.96, 0.88], glow: [1, 0.3, 0.42] },
  counters: [
    { key: "removed", label: "Pulled", final: "412" },
    { key: "acres", label: "Acres", final: "3.2" },
  ],
  offer: "restoration",
};
