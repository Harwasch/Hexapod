# Drone walkthrough

Open index.html directly in a portrait browser. The request, speech, places, batteries, flight and
transfers are local simulations. No permissions or internet connection are needed.

Use the mic for the example in the field, or type the request. Try `?property` or `?factory` for
the other two places. The rehearsal also recognises “scan my entire property” and “scan the
northwest corner of the factory”. Unrecognised requests, `?offline` and `?slow` lead to drawing
or walking the edge. Only the example phrases are scripted.

Review the numbered areas in Map or 3D. Select a name to edit its edges. H marks the launch
spot. Hatching marks an exclusion. The band follows each place’s simulated error in metres.
Check the wires outside, confirm, then pair. Edit clears the confirmation. The in-flight card accepts
the two buttons, Y and N keys or `guide.spoken("yes")` and `guide.spoken("no")` in the console.
The same hook takes a transcript while Listening. Stop remains available throughout the question.
An unanswered offer returns once on landing. The next battery has a separate review.

Use `?still&property#question`, `?still&factory#volume` or `?still#unanswered` for frozen views.
The mission state list is in mission-review.mjs. The separate SwiftUI DEBUG previews live in
`App/Drone/Apple/MissionPreview.swift`. They show the design using the local Metal point renderer
and skip the pairing and file-transfer steps.

Open `?classic` to start at Spin. Drag the room to orbit or pinch to zoom. Release to resume following.
Pull a wall, hold for one second and slide the thumb to the far end. Enter activates the focused control. Arrow keys move a focused edge.

- Append `?miss` for a failed join, `?lose` for mid-flight lock loss, `?large` for 145% control text
  or `?reduce` for minimal motion. The system Reduce Motion preference also works.
- Open `?unknown` to resume without landing confirmation. Use `?reconnect` or `?blocked` to
  interrupt the flight. Drag the box aside or press Land here. The corresponding iOS DEBUG
  previews use `--drone` with `--drone-unknown`, `--drone-reconnect` or `--drone-blocked`.
  They are visual fixtures only and send no aircraft commands.
- Append `?still#explore` to inspect a single state. All state names are in flow.js.
- A light impact accompanies an edge release or placement. Pair confirmation and the end of the
  take-off slide get a medium impact. Stop fires on contact with a rigid impact.
- From the repository root after pnpm install, use the following commands for the 2× stills
  and a two-battery walkthrough. The interaction checks cover Stop, both landing actions and camera gestures.

```sh
out="$HOME/.cache/drone-scan/out/d/review"
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/mission-check.mjs
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/mission-review.mjs "$out"
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/mission-walk.mjs "$out"
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/check.mjs
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/review.mjs "$out"
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/walk.mjs "$out"
```

Instrument Sans and its OFL notice come from the phone redesign. The shim copies can be
removed when the redesign lands by pointing the CSS at App/Fonts and removing the duplicate
font registrations in project.yml.
