# Drone walkthrough

The iPhone camera shows **Drone** only while idle with the hidden `drone` preference enabled.
The default destination is a **Simulated** room. The host can supply a console with
`makeDroneConsole`, which runs on tap. In Debug, `-drone YES --drone` selects the classic
walkthrough after that same tap. No launch observer opens a screen.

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
The mission state list is in mission-review.mjs. The SwiftUI rehearsal and DEBUG previews live in
`App/Drone/Apple/MissionPreview.swift`. They show the design using the local Metal point renderer
and simulate pairing and saving.

Open `?classic` to start at Spin. Drag the room to orbit or pinch to zoom. Release to resume following.
Pull a wall, hold for one second and slide the thumb to the far end. Enter activates the focused control. Arrow keys move a focused edge.

- Append `?miss` for a failed join, `?lose` for mid-flight lock loss, `?large` for 145% control text
  or `?reduce` for minimal motion. The system Reduce Motion preference also works.
- Open `?unknown` to resume without landing confirmation. Use `?reconnect` or `?blocked` to
  interrupt the flight. Drag the box aside or press Land here. The corresponding iOS DEBUG
  previews use `-drone YES --drone` with `--drone-unknown`, `--drone-reconnect` or `--drone-blocked`.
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

The app and rehearsal share For the iPhone comparison use Firefox. The camera plates use the room artwork in
`redesign/Scene.dc.html` with the current CameraScreen controls. The review captures
camera off and on and ten property states at each size and text scale. The mission
check exercises all three sites, equal answer styling and the 75 pt clearance to Stop.

```sh
out="$HOME/.cache/drone-scan/out/ios-hook"
~/.cache/drone-scan/bin/compile timeout 280 node apps/ios/design/drone/ios-review.mjs "$out"
~/.cache/drone-scan/bin/compile timeout 280 node apps/ios/design/drone/mission-check.mjs
```

Instrument Sans and its OFL notice in `App/Fonts`.

## Flight pictures

Open `screen.html?screen=a` (Glide) or `screen.html?screen=b` (Pair). Add `&web` for the place
page, `&large` for 145% text or `&refuse` to decline a request. Try `&still#question`,
`#tap`, `#lost` or `#clear`. These are local pictures with simulated replies and a short
texture reveal. They send nothing. The [first review](critique.md) records the design choices.

From this directory, run each command separately. The review writes both sheets and 24 stills
to `flight-screen/`. Add `--bake` to rebuild the room and camera after changing their geometry.

```sh
taskset -c 0,1 nice -n 15 node screen-review.mjs
taskset -c 0,1 nice -n 15 node screen-check.mjs
```

### Glide, phone revision

Open `glide.html?screen=a2#explore` and change the fragment to `#question`, `#paused`,
`#home`, `#clear`, `#lost` or `#camera`. Add `&large`, `&still` or `&refuse` before the
fragment. The local room and camera views use two offline renders of the same furniture.
The position and request replies are simulated. There is no spot selection or web view.

Run these separately here. The review writes only `flight-screen/a2.png` and `flight-screen/a2/`.
Rebuild the lighting only when editing the room, with `taskset -c 0,1 nice -n 15 node glide-room.mjs`.

```sh
taskset -c 0,1 nice -n 15 node glide-check.mjs
taskset -c 0,1 nice -n 15 node glide-review.mjs
```

For the silent walkthrough, run `taskset -c 0,1 nice -n 15 node glide-film.mjs` separately.
It uses the local Playwright FFmpeg binary on Linux. The film adds a simulated texture
reveal and steps through the return in compressed time. It ends at the landing question.
