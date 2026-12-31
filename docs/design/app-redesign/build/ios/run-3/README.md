# Third Mac run

Commit `a83fce5b3`, GitHub run 52898071422 (build 86), simulator with made-up rooms. Nothing was sent to TestFlight.
Five of the six screen tests passed. `testSettingsLiveSplatToggle` failed: the test could not find a position for the Live splat switch.
`23` is cut from that test's screen recording and shows the row on screen; its last picture is after the app closed.
One test file did not compile, so the second group of unit tests did not run.
Each sheet reads left to right in test order. The purple edge is the sheet, not the app.

Where to look:

| What | Sheet |
| --- | --- |
| Still pictures of every room in Places | `08`, `16`, `20` |
| Drawn room for a moment, until the picture is ready | `05`, `19` |
| Rooms open with the near walls hidden, and closed with Walls on | `10`, `11` |
| Incomplete scan without a readable picture | `20` |
| New switches | `10`, `11`, `23` |
