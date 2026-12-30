# Places on the web

The pictures use the e2e fixtures, two generated video streams and the prototype's made-up rooms. No models or fixtures ship with the site. The step 2 commit retains the original before and after pairs. The review set here replaces those pairs to keep the download small.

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

The five sizes are 390 × 844, 360 × 640, 844 × 390, 820 × 1180 and 1440 × 900. The website uses the prototype’s Phone 1 layout. The prototype’s layout picker is absent. The Places and account pictures in `step-6/` replace the older set in `step-3/`.

The pictures do not imply access to live site data. The page shows no estimated coverage, alignment error, camera delay or frame rate. Measured registration quality and residuals are shown only where available. It does not make up a historical video frame or a camera pose.

### Review at phone and desktop sizes

| Screen           | 390 × 844                                | 1440 × 900                                  |
| ---------------- | ---------------------------------------- | ------------------------------------------- |
| Places           | [Phone](step-6/places-390x844.jpg)       | [Desktop](step-6/places-1440x900.jpg)       |
| First visit      | [Phone](step-6/empty-390x844.jpg)        | [Desktop](step-6/empty-1440x900.jpg)        |
| Activity at rest | [Phone](step-3/place-390x844.jpg)        | [Desktop](step-3/place-1440x900.jpg)        |
| Activity open    | [Phone](step-3/timeline-390x844.jpg)     | [Desktop](step-3/timeline-1440x900.jpg)     |
| Place menu       | [Phone](step-3/menu-390x844.jpg)         | [Desktop](step-3/menu-1440x900.jpg)         |
| Visitor menu     | [Phone](step-6/guest-menu-390x844.jpg)   | [Desktop](step-6/guest-menu-1440x900.jpg)   |
| Expert           | [Phone](step-5/expert-390x844.jpg)       | [Desktop](step-5/expert-1440x900.jpg)       |
| Compare          | [Phone](step-5/compare-390x844.jpg)      | [Desktop](step-5/compare-1440x900.jpg)      |
| Simulate         | [Phone](step-3/simulate-390x844.jpg)     | [Desktop](step-3/simulate-1440x900.jpg)     |
| Ready to record  | [Phone](step-6/ready-390x844.jpg)        | [Desktop](step-6/ready-1440x900.jpg)        |
| Recording        | [Phone](step-6/recording-390x844.jpg)    | [Desktop](step-6/recording-1440x900.jpg)    |
| Uploading        | [Phone](step-6/uploading-390x844.jpg)    | [Desktop](step-6/uploading-1440x900.jpg)    |
| Uploaded         | [Phone](step-6/uploaded-390x844.jpg)     | [Desktop](step-6/uploaded-1440x900.jpg)     |
| Building         | [Phone](after-scan/building-390x844.jpg) | [Desktop](after-scan/building-1440x900.jpg) |
| Build failed     | [Phone](after-scan/failed-390x844.jpg)   | [Desktop](after-scan/failed-1440x900.jpg)   |
| Visitor          | [Phone](step-6/guest-390x844.jpg)        | [Desktop](step-6/guest-1440x900.jpg)        |
| Sign in          | [Phone](step-6/sign-in-390x844.jpg)      | [Desktop](step-6/sign-in-1440x900.jpg)      |

## Activity and recordings

The `step-3/` series adds a closer look at the ruler at each size. The Office pictures use the prototype's torn model, locally unpacked with its material colours. Office has only one model in the fixture. Its two views show the same geometry. The living room has different dated models. The closed timeline is in `place`. On phones, `cameras` shows the tray and `camera-open` shows one enlarged picture. On larger screens, the tiles are already in `place` and `cameras` shows the enlarged picture. Its cameras have live pictures and no recording at the earlier date.

Activity counts each visible event once at its start. Recording spans have separate rows. Drag Activity to zoom to an interval, the ruler to seek and the other rows to pan. Use the wheel or pinch to zoom. Double tap or choose Fit to see the whole period. Rows controls visibility and order. Events lists individual jumps. On a phone the time controls are in the open timeline's menu. The place menu nests Keep improving under Improve and shows Centre after the view moves. Report, Privacy and Terms share the last line of each place menu, including the visitor’s menu. They also remain in the account menu on Places. Returning via Places keeps the place selected for Report.

The scope check above was repeated for the timeline. Neither the 33 globe specs nor the seven worlds specs import the changed code. The unchanged pages have no dependency on the timeline, room, guest or capture styles or scripts.

## After a scan

The pictures in `after-scan/` show a simulated walk in the same room. The test supplied the poses, the upload acknowledgements and the stages. The browser shows the part of the path confirmed so far during upload. The next stages have the uploaded path and their own frame counts. The frames indicate the share reported for the stage. The service does not identify the individual photos it processed. There is no fill between readings. An unknown fraction has no meter or lit frames.

Scan more takes the Scan button’s place and uses the existing phone and camera dialog. The status appears above Activity on phones and beside the place name on larger screens. After a browser scan, the owner can open the scan or scan more in the same place. A visitor keeps the save and sign-in flow and can start again. A failed build offers Scan again. Retry on the upload screen continues an interrupted transfer. The place menu and its Expert group share Improve. Keep improving is there throughout. Improve an area needs a ready build, a price and a duration.

The second import check found the same entry and spec boundaries. No additional route, room model or fixture ships with the website.

## Expert

The `step-5/` pictures show the dock, the phone sheet, the Office scan and Compare. At 390 × 844 and 1440 × 900 the series includes each Expert section. Model and Robot appear inside Simulate. The robot chooser opens over the room on [a phone](step-5/robot-chooser-390x844.jpg) and [a computer](step-5/robot-chooser-1440x900.jpg). Closing a temporary panel returns to the desktop dock while Expert is on. Scan lists its available actions by name. Camera rows open the camera and show its connection state or last sighting. The phone picture of an unaligned scan uses the release test's triangles. The date buttons switch between the scans. Line up opens the existing move and turn controls.

[Picking the chair](step-5/office-chair-open-1440x900.jpg) shows the simulation test’s three simple shapes with the Office framing. The selected box represents the chair. The click uses the current camera to project its centre into the canvas.

Measure picks visible surface triangles. Distance uses the 3D segment, height the vertical difference, and area the polygon's footprint on the floor. The arrow keys move the crosshair on the focused scene. Shift moves a pixel at a time. Enter sets a point. A gap in a torn scan has no measurement.

Compare uses the two selected scan end times. The same camera draws both at the current scale, including in flat projection. The timeline keeps its previous range and position. The proof uses two different living room models. The dates, opacity and measurement readings in the pictures come from those fixtures and selections. The production controls have no preset scan facts, lens or wall dimensions. Prices and minutes come from the build options.

The import check covers the Expert tools too. Only the place entries and their harnesses reach this stage renderer.

## Places and Scan

The `step-6/` pictures use Chromium with reduced motion and local responses. The phone and desktop views were checked against the prototype at 390 × 844 and 1440 × 900. The other three sizes cover a short phone, landscape and a tablet.

| Pictures                                                                                                       | What to look for                                                                                                                                                         |
| -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `empty`, `new-place`, `one`, `two`, `three`, `places`, `twelve`                                                | First visit, naming a place and the gallery with one, two, three, four and twelve places. A live place gets the largest picture. Otherwise the newest scan does.         |
| `building`, `long-name`                                                                                        | Reported progress, failed alignment, missing pictures and no scans. A long name stays available on the link.                                                             |
| `place-menu`, `delete-place`, `undo`, `deleted`, `merged`                                                      | More, hold or right click opens the scan count and available actions. Deleted places keeps Restore after Undo goes away. Merged scans lists the individual visits.       |
| `account`, `delete-account`, `sign-in`, `offline-places`, `missing`                                            | The account menu, confirmation, sign-in frame and recovery actions. The sign-in service is simulated locally.                                                            |
| `first-device`, `qr`, `pair-code`, `add-camera`, `guest-code`                                                  | A new room, Scan with a browser or app code, Camera and the guest code. The test codes cannot pair a device.                                                             |
| `permission`, `denied`, `unsupported`, `offline`, `token`, `expired`                                           | Waiting for the camera, access failures and the way back. The permission prompt itself belongs to the browser.                                                           |
| `in-app`, `unsupported-phone`, `404`                                                                           | A blocked embedded browser can copy the scan link. A browser without camera support shows a phone code when available and Places otherwise. Missing addresses lead home. |
| `ready`, `quality`, `recording`, `warning`, `tracking`                                                         | A generated room supplies the camera stream. The browser records it. The fixture supplies the light and tracking warnings.                                               |
| `uploading`, `upload-failed`, `uploaded`, `stopped`, `stopped-failed`, `guest`, `guest-menu`, `guest-building` | A local upload acknowledgement and a retry appear over the last still. Once the room arrives, the owner can open the scan and a visitor can save it.                     |

The menu sits beside each name, always visible on touch screens and shown on hover or keyboard focus on a computer. Holding a place tolerates 10 px of movement. A guest reopening a stopped scan sees Building your scan until the first surface arrives.

Scan on Places opens New place. For another visit, open the place and choose Scan. Phone shows the available code and offers Use this camera when browser capture is enabled. Camera opens Tapo pairing. The phone starts a walk, while a stationary browser can stay in the room as a camera. The camera pictures show the walking flow at all five viewport sizes.

There is no simulated coverage mask, model inset or guessed camera destination during recording. The direction ring needs a measured heading. The gallery uses the existing cached models, linked images and thumbnails. A small drawing of a room stands in for a missing picture. A scan's date replaces progress when no job is available. A job without a reported fraction has no percentage or bar. The place list has no owner attribution or per-place connection history to display. The Offline picture shows loss of the list connection.
