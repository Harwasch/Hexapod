# Build plan: the new design in the iPhone app

Built at the same time as `BUILD-WEB.md`, shown and released together. The design is `prototype/` on `codex/research-app-redesign`
(1a142382a) at phone size, layout 1. Native SwiftUI and the app's Metal viewer, no web view. Base: the newest `origin/claude/release`,
branch `codex/feat-app-redesign-ios`, only `apps/ios`.

**Do not touch how a scan is recorded, saved, repaired, uploaded or freed**: ScanRecordingWorker, SessionJournal, LiveSegments, VideoRecovery,
CaptureUploadQueue, CaptureInventory, RoomPublisher, and the ScanRecovery and Quarantine folders. This is a new face on the same machine.
Scans already on the phone must open as before.

1. **Look.** The website's tokens in `HexStyle` and `ScanStyle`: near-black, white main button, teal live only, red recording only;
   Instrument Sans (its licence is in the prototype) in place of the present three families; Dynamic Type still works.
2. **Two screens.** Places, then the place full screen. Tapping a place opens its 3D at once: the scan list, scan detail and "View 3D"
   stops go away as steps. Scans move to "...".
3. **Place, layout 1.** Back, name, "..."; the bare activity line; Cameras, round Scan, Simulate. One thing open at a time.
4. **Timeline.** Activity that opens into rows, from the same routes the website reads. Dragging changes the 3D to that date.
5. **Scan.** The camera at once, place chip, record with time, small growing 3D; after Stop the place itself with one line and one word.
   No separate building screen.
6. **Expert.** The half sheet with only what works on the phone: view layers, walls, measure, time, scan facts, Improve, Export. A
   section whose function the phone cannot do yet is absent, not disabled.
7. **Simulate** shows the place's model with the robot if the phone can draw it; otherwise the button is absent until it can.

Everything reachable today stays reachable, or is listed in a table with the reason. The old Settings advanced rows stay hidden as now.

**Proof.** Logic (timeline scale, histogram, one-open-at-a-time state, selection) goes in `App/Support` or a module with Linux tests. Every
Linux package suite passes on hwgeekom, and a source review of every new Apple API is written down, before any Mac minute is
spent. Then **one** Mac run without TestFlight for the compile, tests and screenshots of each screen. TestFlight only on the owner's word.

**Release order.** The phone build must read every code and link the website shows before the website shows it.
