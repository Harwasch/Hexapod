# Fixed camera follow-up

## Unknown Tapo lens

TP-Link specifies optical horizontal fields of view of
[75.2° and 83°](https://www.tp-link.com/uk/compare/?productIds=76774%2C77300&typeId=19)
and [120° on the C125](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c125/).
At 640 wide, width divided by twice the tangent of the half angle gives
185–416 px for a rectified pinhole. Allow for cropping and radial optics.
Prefer seeds in 0.28–0.75 image widths within 20% of the best coarse score.
This is a ranking prior. Keep the extended search for strong evidence and
respect reported intrinsics. No calibrated distortion coefficients follow
from a field of view. Start with zero distortion, hold the seed fixed
through PnP, and try a pose-only update with all retrieved correspondences
for weak support. Require at least 16 points, 4% hull and 0.0025 m² spread
before freeing the lens. The final two-pixel, patch, agreement and lens
checks still apply. All these decisions precede the new evaluation.

A pooled seed uses the largest deduplicated pool within one visit. Individual
views can still seed independently. Group by phone and gaps over 30 minutes
in receivedMs among selected views. A reused phone with missing timestamps or
backfilled photos may collapse visits. Joint adjustment uses all views.
When two visits each contribute at least 16 patch matches, require two visits
with at least 16 uncorrected inliers apiece as well as the distinct frame
baseline. This cannot repair arbitrary drift.

## Synthetic development checks

Use sim.patch_probe.run with case 1 and 3 at seed 41. The top matches
were 29/28/27 and 33/32/28. All 42 coarse trials per case gave zero inliers.
Case 2 at seed 12 gave 34–35/70, 31–33/49 and 16–18/46. Both strongest
views shortlisted 1200 and 1025 px in the old solver. Refinement left
13–14 points, 0.64–0.69% hull and about 0.001 m² spread. The joint chance
test alone allowed counts with too little coverage. A separate noise draw
(seed 91) produced two clipped trials. The extremes of focal ranking and
clipping did not coincide reliably. These controls isolate mechanisms,
without modelling exact lens behaviour. With the prior the two strongest
views tried 397 and 465 px and failed at 1.22% joint coverage. A distributed,
lower-noise positive control passed sparse geometry. The controls supply no
image patches and cannot establish a registration.

Run `python -m sim.visits` then `python -m sim.worker_replay visits` from
tools/live. Three synthetic walks of 30/31/31 photos include lighting
changes, moving objects, holes and offsets up to 3 cm per visit. This is
a separate image experiment. The release already found the feature wall
at 1.41 cm and 0.27°. The new worker found it at 0.66 cm and 0.21°, with
731 sparse inliers across 12 retrieved photos versus 128 across four in
the uniform sample. All three visits confirmed it. Both reverse cameras
remained uncertain. The simulated wide views had more texture than the
small-patch controls. No real camera outcome is established.

The four-core, 4 GiB local emulation with one OpenCV thread took 7.91 s
wall and 7.86 s CPU cold over eight ticks (102 preview reads), then 2.41 s
wall and CPU warm on forced retry (zero reads). Peak RSS was 379.33 MiB
over both phases with 36.84 MiB retained scan buffers. Add seven four-second
sleeps cold and allow for transport and contention. The uniform release
took 4.21 s cold, 2.63 s warm and peaked at 291.04 MiB with only 12 reads.
