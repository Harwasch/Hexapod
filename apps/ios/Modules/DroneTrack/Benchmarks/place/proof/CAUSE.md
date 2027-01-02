# Where pictures-only localization breaks

**Development diagnosis only.** The dominant failure depends on the scan.
The XYZ intervention implicates range quality at existing sites. Rotation
has no usable triangulated view. Desk has landmarks but lacks a supported
fit. There is no LiDAR-type prerequisite on this path. The tracker gets
a depth grid, camera transform and errors through the same interface.

These are engineering controls for the frozen tracker 34caf0c40 with the
b0046a143 distance overlay, before testing a second proof. Each entry counts
pictures with a right lock over the complete development feed. All remaining
pictures were silent. No wrong or unknown output or position overrun occurred.
Use the independent evaluation results for performance estimates.

| Scan intervention                                   | XYZ / 246 | Rotation / 221 | Desk / 184 |
| --------------------------------------------------- | --------: | -------------: | ---------: |
| Metric pictures only, 8%                            |         5 |              0 |          0 |
| Remove the 1.02 global scale about launch only      |         1 |              0 |          0 |
| Change only declared error to 2%                    |         9 |              0 |          0 |
| Restrict triangulation to common valid sites        |         1 |              0 |          0 |
| Substitute reference ranges at those sites          |       117 |              0 |          0 |
| Expand reference ranges to all available sites      |       121 |              1 |          1 |
| Common reference sites, 2%                          |       144 |              0 |          0 |
| All reference sites, 2%                             |       142 |              2 |          1 |
| All reference sites with reference camera poses, 8% |       175 |              2 |          1 |
| Same with 2% (RGB-D control)                        |       193 |              3 |          1 |

- XYZ had 731 lifted points in eight accepted views, positive fit support
  on 147 pictures and 134 holds. On the common input mask, replacing range
  increased supported pictures from 144 to 220 and reduced holds from 138
  to 40. The unchanged discontinuity check retained 335 versus 340 points.
  Adding sites raised that to 1,571 for only four extra right answers at
  8%. The remaining camera-pose error also matters (121 to 175). Confidence
  includes a range-dependent term, so understating error can force more
  answers. These controls give no permission to do that.
- Rotation accepted zero views and refused the scan. The triangulator skips
  pairs below 10 cm translation and requires consistent two-way tracks and
  positive depth. The tracker needs 12 lifted points per usable reference.
  The dense swap recovered eight views but very few locks.
- Desk accepted three views and 106 points with zero supported pictures.
  Substituting ranges on the common sites still gave zero supported fits.
  Adding sites produced six views, 1,741 points and 57 supported pictures,
  but 51 holds and just one lock. Counts at these stages can overlap.

The 1/2,931 historical result used a different tracker and six recordings.
The same development inputs on this revision are not that denominator.
Reference depth means the synchronized public RGB-D proxy, with its own
noise and holes. Removing scale divides both depths and offsets from the
last camera by 1.02. It leaves residual pose drift. No true flight depth
enters the replay. No conclusion about the owner's private scan follows.
