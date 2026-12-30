# Picture contradictions in automatic placement

## Development protocol

**Every previously used seed is development data.** Render each pair once, run live once and compare all three rules at that same transform. Keep the previous grid (384 revisits, 40 printed, 20 identical floor, 20 layout only), the four initial cases separately and six public fits even though live refuses them. Timing and the old 43005 diagnostic are separate from selection. No camera moves.

Use up to eight evenly spaced query photos and the nearest reference by position and forward direction. Require observed smooth depth within 100 mm, texture standard deviation at least eight, and sample half-metre cells away from boundaries by 20 mm. A cell agrees when its median normalised correlation exceeds 0.5. Each of three spatial regions needs at least three voting cells. At most half agreeing in any one region holds the link.

- A searches two pixels either way at a 320-pixel long edge.
- B adds the projected 100 mm live tolerance at each depth. Each patch independently takes its best match.
- C uses B's range to estimate one translation parallel to the image plane per picture pair. Odd checkerboard cells estimate it. Only even cells vote. Take the component medians of peak pixel offsets scaled by depth over focal length. Limit the vector to 100 mm with zero rotation (live allows 3°). Require at least three distinct odd cells agreeing within two pixels. Otherwise use A. Each voting patch searches only two pixels around the predicted shift at its own depth.

The original 15 cm bend on 43005 put the first two held cameras 79 and 67 mm off. The median best offset was three pixels, outside A. A wider diagnostic search raised one region from 2/10 to 10/10. Independent wide searches can also reward accidental peaks.

Development seeds are 60001–60004 for initial checks, 61001–61040 for the shared rug and pictures, 61101–61120 for layout alone and 61201–61220 for the identical floor too. Revisit bases are 62001, 65001 and 66001. Add 100 times the zero-based kind index (ordinary, sparse, repeated, chair moved, chair and books moved, half replaced, night, colour cast), then 0–15 for 40, 18, 8 and 4 photos crossed with 0, 3, 8 and 15 cm bends. Rotate full, partial, narrow and short-within-long walks and 2.5, 5, 7 and 12 m widths. Public Freiburg 1 desk, desk2, xyz and room in combination order use 63001–63006. Timing uses 64001 and 64002 for revisits. Separate timing pairs 64003 and 64004 share the printed rug and pictures, so they can exercise both passes.

First require about one false hold per 50 live revisit joins or less, rounding the allowed count to the nearest whole pair. Among qualifying rules favour the most wrong joins caught. Prefer A to C unless A misses that limit or C catches clearly more wrong pairs (two-sided paired exact test at 5%).

## Decision recorded before the fresh run

| Main development set    | Pairs | Live joins | A narrow holds | B wide holds | C shifted alone | C with zero-shift check |
| ----------------------- | ----- | ---------- | -------------- | ------------ | --------------- | ----------------------- |
| Shared rug and pictures | 40    | 40         | 38             | 17           | 38              | 38                      |
| Same floor too          | 20    | 20         | 18             | 16           | 18              | 18                      |
| Layout only             | 20    | 0          | —              | —            | —               | —                       |
| True revisits           | 384   | 193        | 7              | 1            | 5               | 4                       |

**Choose C with the zero-shift check.** During development the shifted prediction alone rescued three of A's true holds but introduced one new one (62111). Zero displacement is itself a valid common shift. Keep the live link whenever the original narrow check accepts it. Only if A contradicts, try one coherent prediction per picture pair and require the complete region test to contradict again. A patch cannot choose between the two passes. This development refinement is the intersection of the two already measured hold sets, so it needs no second render or live fit.

Four false holds in 193 joins (2.07%) meet the rounded limit of four. A missed that limit. C retained exactly the same 56 wrong joins caught by A against B's 33. C's false holds were 65415, 66412, 66415 and 66604. Of the four initial pairs, live joined three. A and C held both wrong ones, B neither. All kept the true join. Live refused all six public pairs. All three rules kept the candidate fits when tested separately. The public data use Freiburg 1 lens correction and nearest depth within one frame. Motion capture at these timings is uncertain by about 1 cm. Live and B reproduced every earlier decision across all 474 cases. On a separate replay of 43005 all three kept the live join with the current picture sampling. The earlier failure used different held bursts.

## Fresh seeds fixed before scoring

Only the selected rule. Printed pairs 70001–70060, identical floor 72001–72020. Revisit bases 80001, 83001 and 86001 use the same kind and photo/bend offsets as development. Keep all 288 pairs with widths above 2.5 m. Keep eight 2.5 m controls from the first base, one per kind, with photo-count index equal to kind index modulo four. They cannot count towards the 150 required joins. Only if short, add the full larger-width grid at 89001. No retuning. Report two-sided exact 95% binomial intervals on holds per live join.

## Fresh results

| Pair type                         | Pairs | Live joins | Held | Held / live | Exact 95% interval |
| --------------------------------- | ----- | ---------- | ---- | ----------- | ------------------ |
| Shared rug and pictures           | 60    | 60         | 59   | 98.33%      | 91.06–99.96%       |
| Identical floor too               | 20    | 20         | 20   | 100%        | 83.16–100%         |
| All look-alikes                   | 80    | 80         | 79   | 98.75%      | 93.23–99.97%       |
| True, 5–12 m                      | 288   | 193        | 2    | 1.04%       | 0.13–3.69%         |
| True, 2.5 m controls              | 8     | 0          | —    | —           | —                  |
| True with four photos, all widths | 74    | 25         | 2    | 8.00%       | 0.98–26.03%        |
| True with 8–40 photos, all widths | 222   | 168        | 0    | 0%          | 0–2.17%            |

Only one look-alike got through, 70003, with full overlap and the same printed rug and pictures. Two regions disagreed (14/37 and 12/37 agreeing), but the third contained just one usable cell, below the required three.

The second pass released **five of seven** initial true holds and no wrong ones. The two false holds (83415, 86415) were both four-photo narrow overlaps in 5 m rooms with an 8 cm bend, a moved chair and books. The failing regions had 3/9 and 6/12 agreements respectively. These factors coincide in the grid, so it cannot separate their effects. The measured rate is below 2%, but the confidence interval extends higher.

Live joined 29, 25, 23, 24, 25, 10, 26 and 31 of 37 pairs per kind in the order above. All 376 fresh pairs completed. Live skipped 22 empty grids across 20 pairs. No reserve seeds were needed. Intervals describe the simulated mix. Identical visible surfaces cannot be distinguished.

## Time and memory

| 40 photos per scan | Budget | Live joins / held | Total seconds | Check seconds | Extra peak MB | Process peak MB |
| ------------------ | ------ | ----------------- | ------------- | ------------- | ------------- | --------------- |
| 2 scans, revisit   | 20 s   | 1 / 0             | 14.40         | 0.022         | 1.95          | 244             |
| 2 scans, revisit   | 300 s  | 1 / 0             | 14.37         | 0.024         | 1.94          | 296             |
| 2 scans, printed   | 300 s  | 1 / 1             | 14.06         | 0.049         | 2.43          | 294             |
| 12 scans, revisit  | 20 s   | 0 / 0             | 70.41         | 0             | 0             | 725             |
| 12 scans, revisit  | 300 s  | 11 / 0            | 69.80         | 0.248         | 1.98          | 725             |
| 12 scans, printed  | 300 s  | 11 / 11           | 146.10        | 0.522         | 2.44          | 729             |

Both passes share two seconds within the live deadline. At 20 seconds with 12 scans, live spent the budget preparing views and the shortlist and skipped all 11 neighbours. Its time check is between fits. Each timing ran once in a fresh process. Total includes JPEG decoding and live matching, excluding rendering and database I/O. Process peak includes generation. Extra is RSS above check entry sampled every millisecond. Reuse and short spikes limit precision.

From `tools/live`, run `heavy python -m sim.place_check` with `dev`, `fresh` or `timing`. Use live Python with API dependencies on `PYTHONPATH`, single-threaded numerical libraries and `TUM_DATA` pointing to the extracted public sequences. Each JSON line is one comparison.

## Scope and rollback

Re-alignment runs after Stop and builds (`api/v1/scenes.py:1472–1494`, `worker/runner.py:1137–1154`, under `apps/api/app`). It skips hand placements, confirmations, transfers, existing links, same-group matches and inferred depth (`tools/live/buildup/worker.py:675–687`).

The phone confirms with the suggested place as `choice` (`api/v1/places.py:369–411,718–747`). A wrong automatic **start** match stays locked (`services/place_graph.py:310–325`). Covering it requires measured views and time before granting the pose or a provisional grant that can unwind already streamed evidence.

Restart API and worker with `PLACE_CHECK=false` or revert. Both ignore the single inactive `picture-contradiction` row per place and pair, containing region counts and the retained relative pose. Only `undone` prevents retry.
