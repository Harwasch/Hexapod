# Places on the web

The matching files in `before/` and `after/` show the same synthetic room, two generated video streams and a dated visit. The local fixture combined the e2e timeline data with the prototype's made-up room. No room assets ship with the site. The reference build was `d5ec21a1e`. The web tree was unchanged at `0cac1a877`.

Each size has the places list, the room, cameras, menu, simulation, open timeline and a past scan. On large screens the tiles are already visible, so the camera picture shows one opened. On the original desktop this was the tile's detail control. The original simulator had no published robot in this fixture. Keyboard focus is visible after seeking to the first scan.

## Scope check

I traced static and dynamic imports, HTML entries and CSS imports, then checked the production chunks with `pageGraph` from `apps/web/scripts/check-bundle.mjs` and their source maps. The counts below exclude libraries with a similarly named scene directory.

| Entry or spec group                                            | Imports from the web scene or capture directory |
| -------------------------------------------------------------- | ----------------------------------------------- |
| Globe, admin, report, view, worlds, landing, finder and upload | None                                            |
| 33 specs selected by `SCENE_SPECS`                             | None                                            |
| Seven worlds specs                                             | None                                            |
| Places, guest, camera and scan                                 | Yes                                             |
| Steadiness harness                                             | Yes, covered by `scene-steady.spec.ts`          |

The six page comparisons used Chromium at 1280 × 800 with local responses, reduced motion and external requests blocked. These pictures stayed outside the repository. All six pages had identical CSS rules. Admin, report, view, worlds and landing also matched pixel for pixel. The globe's moving WebGL image differed between frames. A second pair with just the canvas hidden matched pixel for pixel, including the controls and onboarding.

## Style inventory

Across scene and capture styles, including guest and agent, the base had 156 distinct literal colours (147 hex), 16 pixel type sizes and 21 border-radius declarations by distinct value. The shared sheet has seven colour literals, five type sizes and three radii. Translucent surfaces and lane tints derive from the palette. Square edges and top-only rounding still use zero and combinations of the radii. The existing local Instrument Sans font and its licence matched the prototype byte for byte.

## Reading the pictures

The list still uses the current place cards. The activity line counts existing events and recording boundaries. Opening it retains the current event, device, replay and alert controls. The later timeline and place-card steps are separate. The space occupied by the prototype's layout picker is available to the room on the website.

The pictures do not imply access to live site data. The page shows no estimated coverage, alignment error, camera delay or frame rate. Measured registration quality and residuals are shown only where available. It does not make up a historical video frame or a camera pose.

## Activity and recordings

The `after/` pictures are the starting point for step 3. The `step-3/` series adds a closer look at the ruler at each size. The Office pictures use the prototype's torn model, locally unpacked with its material colours. Office has only one model in the fixture. Its two views show the same geometry. The living room has different dated models. Its cameras have live pictures and no recording at the earlier date.

Activity counts each visible event once at its start. Recording spans have separate rows. Drag Activity to zoom to an interval, the ruler to seek and the other rows to pan. Use the wheel or pinch to zoom. Double tap or choose Fit to see the whole period. Rows controls visibility and order. Events lists individual jumps. On a phone the time controls are in the open timeline's menu. The place menu nests Keep improving under Improve and shows Centre after the view moves.

The scope check above was repeated for the timeline. Neither the 33 globe specs nor the seven worlds specs import the changed code. The unchanged pages have no dependency on the timeline, room, guest or capture styles or scripts.

## After a scan

The nine pictures in `after-scan/` show a simulated walk in the same room. The test supplied the poses, the upload acknowledgements and the stages. The browser shows the part of the path confirmed so far during upload. The next stages have the uploaded path and their own frame counts. The frames indicate the share reported for the stage. The service does not identify the individual photos it processed. There is no fill between readings. An unknown fraction has no meter or lit frames.

Scan more uses the existing phone and camera dialog in a place. After a browser scan, the owner can open the scan or scan more in the same place. A visitor keeps the save and sign-in flow and can start again. The place menu and its Expert group share Improve. Keep improving is there throughout. Improve an area needs a ready build, a price and a duration.

The second import check found the same entry and spec boundaries. No additional route, room model or fixture ships with the website.
