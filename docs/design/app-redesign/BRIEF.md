# App redesign: brief for the clickable prototype

Build a prototype of the redesigned customer app: website (desktop, tablet, phone) and iPhone app, as one responsive
page. Nothing in `apps/` changes. The owner's ask: "a deep dive design review and updated UI/UX that is simple and
understandable and modern". He is "still not completely impressed" by today's screens (`today/*.jpg`; look at them first).

## What is wrong today

1. Three products by the look: the home page (near-black, white, teal), the website (navy, blue) and the phone app
   (green-black, teal and amber, other fonts), with three names. `today/home-page.jpg` is the look he has approved.
2. Controls compete with the place. The loudest thing on a place is a blue "Higher quality" button; around it sit a header,
   a scale, two tools, a panel, a switch and a timeline with a dozen round marks and an unlabelled filter button.
3. The same thing has several words: Sensors/Devices, scan/visit, Live/Now, Scan (a view on the website, an action on the
   phone), Real/Shape on the phone against Scan/Simulator on the website.
4. Colour says nothing: blue is brand, primary, selected and a camera; red is live, the play knob and recording.
5. On the phone app a full-screen 3D view is four screens deep (Places, place, scan, View 3D).
6. A place without a simulator model opens as an empty grid.

## The idea

**The place is the interface.** Two screens only, Places and Place. Everything else is a sheet or a small floating control
over the place. One action, **Scan**. The website on a phone and the iPhone app are the same layout: learn it once.

## Words (use only these)

Places, Scan, Live, Cameras, Simulate, dates. Retired: Sensors, Devices, visit, Now, Manual, Real, Shape, Simulator,
Higher quality (say **Improve**), Cutaway (walls in the way sink by themselves; a **Walls** switch in the menu), Reset (a
**Centre** button that appears only once the view has moved).

## Look

The home page's own system: `apps/home/src/home.css`. Ground #0e0f0f, raised #191b1b, line #2d3030, ink #f5f4f0, mute
#a7aca8. Instrument Sans (`apps/home/public/fonts`). White filled button = the one main action on a screen. Teal #3fd0c9 =
live, and nothing else. Red #ff4d4d = recording, and nothing else. No other accent; the rooms bring the colour. Type sizes:
13, 15, 17, 24, 40 only. Radii: 12, 20, full. Floating controls are one quiet dark glass, never boxed inside boxes.
Motion explains: a card grows into its place, and Back shrinks it again; 200 to 400 ms; off under reduced motion.

## Screens

**Places.** Header: mark and "Teloverse", account button; **Scan** as the main action (top right on a computer; bottom
centre on a phone, in reach of the thumb). Then the places: each a large 3D model on the page's own ground with its name and
ONE status: "Live" (teal dot), "Building 60%" with a thin line, or "2 days ago". No date with minutes, no scan count, no "..."
on every card (hold or right-click, and a quiet "..." on hover). The first place is bigger. Turning the pointer over a model
turns it. Also design: no places yet (one beautiful empty state with Scan), one place, twelve places.

**Place.** Full-bleed 3D, no header bar. Top left: back and the name with a teal Live dot. Top right: Scan (on a computer)
and "...". Cameras: each camera's live picture is a small rounded tile, tied to its spot in the 3D by a thin quiet line; on
a computer a column at the right, on a phone a row above the bottom bar that scrolls sideways. Tapping a tile flies the 3D to
that camera's view and enlarges its picture over it; tapping again flies back. Last in the row: "+ Camera".
Bottom: one bar. A time line and, beside it, **Live | Simulate**. On a phone the bar is: the time line on top, then
Cameras, a round Scan button in the middle, Simulate.

**Time line** (the owner chose its rules, keep them): one simple low line; each camera a thin coloured line lying right on
the next one, here in quiet tints; events on one line, stacked where they overlap, never "+2"; marks say what they mean.
New: at rest it shows only the line and small dots; it opens (names, hours, larger marks) when touched or dragged. Dragging
into the past changes the 3D to that date and shows the date large and calm at the top; a "Live" button brings you back.
An event's label appears beside the handle as it passes. "Tell me when..." (alerts written in one's own words) opens from it.

**Simulate.** The same place, same camera position, dissolving into its model. A robot works in it; tap a thing to move it,
Undo, Save. Labelled "Simulated". If the place has no model yet: the scan stays visible, dimmed, with one button "Build
model". Never an empty grid.

**Scan on the phone.** Tapping Scan goes straight to the camera (fake it: the 3D place seen from inside, grey until looked
at, turning to colour as the view sweeps, as on the home page). Top: close, and the place's name as a chip to choose the
place or New place before starting. Bottom: record button with the time. A small live 3D of the whole place grows in a corner.
After Stop the camera dissolves into that 3D: you are in the place, with one thin line of progress and one word (Uploading,
Aligning, Building, Ready) and "Scan more". No separate building screen, no scan list or scan detail screen.

**Scan from a computer.** The same button opens a sheet with one QR code, and "Use this camera".

**The "..." menu of a place.** Improve (choices with price and minutes, and "Only this area"), Share, Walls, Mouse controls,
Scans (list by date; move, delete), Rename, Delete (with Undo), Report, Privacy, Terms.

**Account.** Email, Storage, Voice, Sign out.

## Hard rules

- Minimal text: no subtitles, captions, helper lines, tips or explainers anywhere. Buttons say what they do in one or two words.
  Every icon button that is not Back, Close or "..." has a visible word.
- At most five controls visible on a place at rest, not counting camera tiles and the line.
- Never bring back full-screen colour fields or a floating white dock (a rejected design). Keep the bones he likes of the
  place page: dark, the model in the middle, cameras at the right, the line at the bottom.
- Touch targets 44 px. Text contrast 4.5:1. Keyboard focus visible. Safe areas.
- "Simulated" stays on simulated things. One small "Made-up data" note in the prototype's own frame, not in the app.
- Nothing overlaps or clips at 360x640, 390x844, 844x390, 820x1180, 1280x720, 1440x900, 1920x1080.

## Material

`apps/home/models/<place>/{mar,jul,dec,sim}.mesh` with `<date>-2048.webp` are finished 3D places with baked textures (position,
texture position, index; `apps/home/src/mesh.js` decodes them): three dates and the simulated version of eleven places, plus
`eve` (evening) textures. The factory and the files directly in `models/` (the living room; also `now`) are the richest.
Use them for real: past dates on the time line show the `mar`, `jul` and `dec` models, Simulate shows `sim`. Convert what you
need to .glb with the picture inside. `apps/home/src/twin.js`, `place.js`, `drone.js` show how the grey-to-colour scan, sinking
walls, people and robots are drawn; reuse what helps. Render the camera pictures from camera positions inside the room.

## Deliver

`docs/design/app-redesign/prototype/`: `app.html` (the prototype, works alone, every screen above reachable by using it),
`app.css`, `app.js` (plain modules, not minified), `models/*.glb`, fonts. three.js pinned from cdnjs or jsdelivr. No other
network requests. Under 12 MB in all, first picture within 2 s, 60 fps on a laptop, smooth on an iPhone; one WebGL context
for the whole app. Hash names open a screen directly: #places, #place, #past, #camera, #simulate, #scan, #building, #empty, #menu, #qr.
`shots/`: a screenshot of every screen at 390x844 and 1440x900, and #places and #place at the other sizes.
