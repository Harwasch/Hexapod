# Independent evaluation on four public recordings

Neither development version qualified. The table shows the least restrictive
test as a diagnostic, fixed before evaluation. It needs two observations at
least 90 ms and 1 cm apart after motion uncertainty, a best-to-runner-up
ratio of at least 1.25 and no intervening failure. All 27 combined rules
and the controls are in [check.csv](results/check.csv). These are offline
answers at exposure. Nothing was forwarded to the tracker.

## Covered pictures

Entries give **right / no answer / wrong**, then the count outside the
stated position limit in parentheses. Coverage means at least 20% overlap
in the pre-existing RGB-D mask for both scan types. Hall has zero covered
pictures. Neither scan type had an issued answer with unknown truth.

| Experiment                            |   With depth | Pictures only |
| ------------------------------------- | -----------: | ------------: |
| Current checked tracker, no new proof | 41/132/0 (0) |  17/156/0 (0) |
| Full proposal, no verification        | 110/61/2 (2) |  57/116/0 (0) |
| Full proposal plus motion alone       | 43/130/0 (0) |  24/149/0 (0) |
| Proposal after reserving pixels       | 66/106/1 (1) |  42/131/0 (0) |
| Split proposal plus image proof only  |  5/168/0 (0) |   0/173/0 (0) |
| Split proposal plus both proofs       |  2/171/0 (0) |   0/173/0 (0) |

Only floor produced confirmations. Both were also correct in the full
proposal control. The median observation span was 0.299 s. First answer
came at 0.299 s. Position error was 5.5 mm median and 7.6 mm maximum,
against limits of 26.2 cm median and 31.2 cm maximum. Maximum turn error
was 0.473° against a maximum stated limit of 13.53°. These wide limits and
two observations do not establish calibration. No pictures-only confirmation
means no measurable confirmation delay or error. The longest continuous
covered gap was 4.733 s for each scan type.

Two observations with ratio 1.5 at the same baseline also gave two right.
At 240 ms and 4 cm each of those ratios gave one right. All remaining
combined settings were completely silent, including every three- and
four-observation rule. No combined rule confirmed a pictures-only proposal.
Motion error allowances covered all 19,165 usable reference pairs across
the four recordings. These are correlated pairs from simulated packets.

## All pictures, including uncovered regions

| Recording |      Depth full |   Depth both |      RGB full |     RGB both | Longest gap with both, depth / RGB, s |
| --------- | --------------: | -----------: | ------------: | -----------: | ------------------------------------: |
| Room      |    50/382/2 (2) |  0/434/0 (0) |   0/434/0 (0) |  0/434/0 (0) |                         43.40 / 43.40 |
| Floor     |    63/339/0 (0) |  2/400/0 (0) |  58/344/0 (0) |  0/402/0 (0) |                         43.81 / 44.31 |
| Desk 2    |     8/185/0 (0) |  0/193/0 (0) |   0/193/0 (0) |  0/193/0 (0) |                         19.30 / 19.30 |
| Hall      |  63/1623/21 (6) | 0/1707/0 (0) | 12/1692/3 (0) | 0/1707/0 (0) |                       170.69 / 170.69 |
| Total     | 184/2529/23 (8) | 2/2734/0 (0) | 70/2663/3 (0) | 0/2736/0 (0) |                       170.69 / 170.69 |

Every wrong frame, including proposal controls, is listed in
[check-wrong.csv](results/check-wrong.csv). The two covered proposal
overruns were room indices 283 and 295, respectively 39.82 cm against
19.77 cm and 15.46 cm against 13.31 cm.

## Scan cause on evaluation

Every answer in the following tracker controls was right. All other
pictures were silent, with zero position overruns. See [swaps.csv](results/swaps.csv)
for all 2,736 pictures by intervention, including covered counts, fit support
and held decisions. The [development diagnosis](CAUSE.md) explains the
paired controls and historical benchmark difference.

| Input to unchanged tracker                         | Room | Floor | Desk 2 | Hall | Total right |
| -------------------------------------------------- | ---: | ----: | -----: | ---: | ----------: |
| Metric pictures only, 8%                           |    0 |    17 |      0 |    0 |          17 |
| Correct global scale only                          |    0 |    27 |      0 |    0 |          27 |
| Change only declared error to 2%                   |    0 |    23 |      0 |    0 |          23 |
| Common sites, triangulated                         |    0 |    25 |      0 |    0 |          25 |
| Same sites, reference ranges                       |    0 |    22 |      0 |    0 |          22 |
| All reference sites                                |    0 |    30 |      0 |    0 |          30 |
| Common reference sites, 2%                         |    0 |     9 |      0 |    0 |           9 |
| All reference sites, 2%                            |    1 |    30 |      0 |    1 |          32 |
| All reference sites and reference camera poses, 8% |    5 |    33 |      0 |    0 |          38 |
| Same with 2% (RGB-D control)                       |    6 |    35 |      0 |    1 |          42 |

Room and desk 2 refused the pictures-only scan with zero accepted views.
Hall accepted two views and 27 points but got no supported fit. Floor
accepted eight and 927 points. It had 185 supported pictures and 154
holds. Unlike XYZ, substituting reference ranges on common sites did
not help on floor. Correcting scale added ten there but could not
create landmarks elsewhere. Changing only declared error is not a
reliable remedy. No intervention alone diagnoses every recording.

After the four intervention tables were saved, the first evaluation
process confused their rows with the coverage table. It stopped before
any confirmation search. A regression-tested reader reused the completed
tables and decoded the same feeds again for the single optical test.
There was no rescoring to choose thresholds. No other recording was used.
