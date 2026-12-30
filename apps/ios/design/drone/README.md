# Drone walkthrough

Open index.html directly in a portrait browser. The rooms, flight, elapsed times and transfers here
are simulated. Drag the room to orbit or pinch to zoom. Release to resume following.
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
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/check.mjs
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/review.mjs "$out"
~/.cache/drone-scan/bin/compile node apps/ios/design/drone/walk.mjs "$out"
```

Instrument Sans and its OFL notice come from the phone redesign. The shim copies can be
removed when the redesign lands by pointing the CSS at App/Fonts and removing the duplicate
font registrations in project.yml.
