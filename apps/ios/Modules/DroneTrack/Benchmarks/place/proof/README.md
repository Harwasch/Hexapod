# Place5 • independent confirmation

**No tested rule is safe enough.** Keep the tracker unchanged. The real
replay retained at most two correct proposals with depth and none without.
In the attack set all 27 combined rules accepted a motion-consistent wrong
trajectory with both kinds of scan. Even four pictures 490 ms and 8 cm apart
with a twofold support margin admitted a 6 m error on a screen with depth
and on equal shelves with pictures only.

The simplest rule below takes two observations, a 90 ms and 1 cm minimum
baseline after uncertainty, and a 1.25 support ratio. It illustrates the
tradeoff. Neither development version qualified. Each cell gives **right /
no answer / wrong**, then position overruns in parentheses.

| Evaluation                                 |         Depth scan |    Pictures only |
| ------------------------------------------ | -----------------: | ---------------: |
| Current tracker, 173 covered pictures      |       41/132/0 (0) |     17/156/0 (0) |
| Full proposals, same pictures              |       110/61/2 (2) |     57/116/0 (0) |
| Both proofs, same pictures                 |        2/171/0 (0) |      0/173/0 (0) |
| Both proofs, all 2,736 public pictures     |       2/2734/0 (0) |     0/2736/0 (0) |
| Both proofs, 546 simulated flights         | 591/8460/231 (231) |  63/9151/68 (65) |
| Same flights with injected false proposals |   0/8625/657 (657) | 0/8789/493 (493) |

The natural simulation failures affected 41 depth flights and 31 RGB flights.
A flat display can reproduce the original wall's appearance and parallax.
A twin can disappear from the rival search if the scan has too few reliable
points there. Relative motion cannot distinguish a fixed translation.
A useful future experiment would require independent evidence unavailable
to a flat copy, such as measured parallax across multiple surface depths,
and an explicit check that competing regions were actually observable.
That idea remains untested. No rule is proposed for integration.

## Where the evidence is

- [Scan cause](CAUSE.md) was committed as 8de9e8b51 following the
  [split](SPLIT.md) at be73eff11. No LiDAR-only gate was found.
  On evaluation, room and desk 2 had no usable triangulated views.
  Hall had 27 points and no supported fit. Only floor locked without depth.
- [Rotation diagnosis](ROTATION.md) at 65e7f3082 attributes all 94 right
  sources. Two of the three tracker outputs coincided with a correct source.
  Only one carried candidate reached the final hold. Confidence was 0.435
  against >0.5, with zero of three agreements.
- [Versions, inputs and scoring method](METHOD.md) were frozen at 11c560cda.
  [Public evaluation](REAL.md) at 9d5bd24c5 covers per-recording results,
  every swap and a recovery from a table-reading error. [Attack results](ATTACKS.md)
  at 83e8f92d1 include the rule grid, timing, errors and negative controls.
  The linked CSVs include every position overrun.
- Zero failures in 546 comparable trials would only imply about 0.55%
  as an upper bound at 95% confidence. A one-in-10,000 per-flight claim
  would need about 30,000 representative zero-failure trials. Here the
  tests have counterexamples. Synthetic phone and flight motion, simplified
  scenes and a finite competitor search do not establish real reliability.

All changes since 34caf0c40 are offline under
`apps/ios/Modules/DroneTrack/Benchmarks/place/proof`. No tracker change,
limit change, deployment, push, merge or pull request. No owner-held
recordings, private scans or reserved homes were accessed.
