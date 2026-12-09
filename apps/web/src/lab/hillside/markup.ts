import type { LabHero } from "../page";

/** Hillside overlay: the headline over the aerial, then the counters as the pass runs. */
export const hillsideHero: LabHero = {
  story: "560svh",
  label: "Simulated pass over a hillside",
  overlay: `<h1 class="lab-h1">It comes back.<br> So do we.</h1>
    <div class="lab-stats" data-stats><p><output data-pulled>0</output><span>Pulled</span></p><p><output data-acres>0.0</output><span>Acres</span></p></div>`,
};
