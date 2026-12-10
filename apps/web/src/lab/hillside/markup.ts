import type { LabHero } from "../page";

/**
 * Hillside overlay: the headline over the aerial, then the counters as the pass runs. The
 * numbers ship at their final values for the still (reduced motion, no WebGL); the scene
 * resets them when it starts.
 */
export const hillsideHero: LabHero = {
  story: "720svh",
  label: "Simulated pass over a hillside",
  overlay: `<h1 class="lab-h1">It comes back.<br> So do we.</h1>
    <div class="lab-stats" data-stats><p><output data-pulled>412</output><span>Pulled</span></p><p><output data-acres>3.2</output><span>Acres</span></p></div>`,
};
