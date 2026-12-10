import type { LabHero } from "../page";

/**
 * Robot's-eye overlay: the one headline, the perception HUD and minimap canvases, the counters
 * (live values, or the finished pass in the still), and the Camera / Scan switch.
 */
export const robotEyeHero: LabHero = {
  story: "220svh",
  label: "Simulated view from the rover's camera",
  overlay: `<canvas class="re-fade" aria-hidden="true"></canvas>
    <canvas class="lab-hud" aria-hidden="true"></canvas>
    <h1 class="lab-h1">It comes back.<br> So do we.</h1>
    <canvas class="re-map" aria-hidden="true"></canvas>
    <div class="lab-stats" data-stats><p><output data-pulled><span class="re-live">0</span><span class="re-final">412</span></output><span>Pulled</span></p><p><output data-acres><span class="re-live">0.000</span><span class="re-final">3.20</span></output><span>Acres</span></p></div>
    <div class="lab-modes" role="group" aria-label="View"><button type="button" data-mode="camera" aria-pressed="true">Camera</button><button type="button" data-mode="scan" aria-pressed="false">Scan</button></div>`,
};
