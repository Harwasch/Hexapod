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
