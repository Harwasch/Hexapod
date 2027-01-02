# Before measurement • place5

No place4 measurement had run when the brief changed. The first trace job
was still waiting. The development and evaluation assignments below are
fixed before running any new recording or simulated flight.

- Choose on TUM 1_xyz, 1_rpy, 1_desk and **A** only. Use this part for
  engineering diagnosis too, including rotation. No headline accuracy
  estimates from it.
- Report on TUM 1_room, 1_floor, 1_desk2 and 2_large_with_loop and
  **B** only. One frozen evaluation pass, including all prespecified
  controls. Keep results separate by scan type. No other recordings.
- Fresh flight indices 0 through 77 are A, 78 through 623 are B. Seed
  202701020403 plus index. Within each block of 13 use tiles, 30% and
  50% unique, shelves, mirror, quarter turn, moving third, moving half,
  stationary camera with moving third and half, bent scan, rolling shutter,
  screen in that order. Each block advances one period through 16, 20, 25,
  30, 40 and 50 cm. B has 546 flight trials. Repeated scans of the same
  flight and injected proposals do not create new trials.
- Diagnose scan construction first on development. Vary metric scale,
  range at the same sites, site availability and the input error declaration.
  Treat substitutions as offline controls only. No changes to production
  sources, gates, limits or outputs. Run the frozen swaps on evaluation
  only with the final measurement.
- For confirmation use the same compressed flight feed and same prefix.
  Keep proposal pixels, verification pixels and telemetry separate. Require
  consecutive agreement and deliberately search for competitors. No use of
  carried landmarks, survey expansion, or flight ground truth. Choose the
  best development coverage among zero-failure candidates, breaking ties
  toward more observations, longer baseline, stronger uniqueness.
- Score at exposure. A supplied answer must be within 20 cm and 5 degrees
  and inside its stated position and turn limits. Count every position
  overrun separately. Count a tile slip even below 20 cm, conservatively
  flagging translation error of at least 0.75 period on repeating surfaces.
  A screen-induced false place or accepted injected false trajectory fails
  regardless of its consistency over time. Unknown reference stays separate.
  Any wrong confirmation fails a rule. Report time and error conditional
  on issuance, whole silent intervals including the tail and zero-failure
  bounds by independent flight. Do not select on evaluation results.
