import type { LabHero } from "../page";

/** Robot's-eye overlay: the camera HUD and the Camera / Scan switch. */
export const robotEyeHero: LabHero = {
  story: "220svh",
  label: "Simulated view from the rover's camera",
  overlay: `<h1 class="lab-h1">It comes back.<br> So do we.</h1>
    <canvas class="lab-hud" aria-hidden="true"></canvas>
    <div class="lab-stats" data-stats><p><output data-pulled>0</output><span>Pulled</span></p><p><output data-acres>0.00</output><span>Acres</span></p></div>
    <div class="lab-modes" role="group" aria-label="View"><button type="button" data-mode="camera" aria-pressed="true">Camera</button><button type="button" data-mode="scan" aria-pressed="false">Scan</button></div>`,
};
