# Round 2: the timeline and expert controls

Continue the prototype in `prototype/` (branch `codex/research-app-redesign`). `BRIEF.md` still holds except where this
file differs. Nothing in `apps/` changes.

The owner, after using round 1: "I generally like the direction you're going. In simplification. However, we still need
some sort of detailed or expert controls. I think that the timeline and the timeline card overall are not quite there for
me. They look almost too cartoonish, too simplistic."

So: keep Places, the place, the cameras and Scan as they are. Redo the timeline. Add an expert mode.

## Why the timeline looks like a toy

A small pill-shaped card floating in empty space; a thick two-colour bar; seven identical fat white dots; a fat
handle; no scale, no times, nothing to read until it is touched. It shows that time exists, and says nothing about it.

## The new timeline: an instrument

Think of a colour-grading suite, an audio editor or a good watch dial: precise, dense where there is data, calm elsewhere.

- **No card.** It is the bottom edge of the screen: full width, one hairline on top, the 3D runs to it. On a phone too.
- **A real scale.** Hairline ticks with times that adapt as it zooms: years, months, days, hours, minutes. Scroll or pinch
  zooms about the pointer, drag pans, double click fits everything. Times in tabular figures.
- **A one-pixel playhead** the full height, with the exact date and time in a small readout that follows it.
- **Marks are fine** (1 to 2 px strokes, never dots or round badges); a scan is a span with its true length; what an event
  is shows by position and a small precise glyph once there is room. Events that overlap read as density, never "+2".
- **Device lines** 2 px, thin, right on top of one another at rest; quiet, desaturated tints. Gaps are plainly empty.
- Snaps lightly to scans and events; arrow keys step event to event, Shift steps finer. Space plays.
- At rest at most 56 px tall on a computer, 48 on a phone. Drag its top edge, or tap, to open it into named tracks.
- Live is the right end: teal playhead and the word Live. In the past the playhead is white and a Live button appears.
- **Data worth reading.** Make up a believable year for Living room: 9 scans, two cameras with outages, about 140 events
  (door, person, moved, changed, one alert of the owner's own), denser on weekday evenings. The models still switch at the
  dates that exist (Mar 4, Jul 9, Dec 28); other scans show the nearest earlier model.

Build **three versions on one shared engine** (same data, zoom, playhead, keys), switched in the prototype's own frame and by
`?timeline=1|2|3`:

1. **Scale**: the barest. Ticks, playhead, fine marks, device lines. Everything else on demand.
2. **Activity**: the same, with a fine bar-per-interval trace of how much happened (events per interval; recomputed on
   zoom), so a busy evening is seen at a glance. Selecting a stretch zooms to it.
3. **Tracks**: like a video editor. One named row each for Scans, every camera, People, Changes, Alerts; rows can be hidden and
   reordered; the resting height shows them compressed, opening gives each 24 px.

They must differ in structure, not in colour. No camera video or stills are kept by the product, so no film strips.

## Expert mode

Off by default; the place at rest gains **one** control at most. One switch, "Expert", in the "..." menu, and the key E;
it is remembered. On, a computer gets one docked panel at the right (about 300 px; the cameras move into it as a section);
a phone gets a sheet with half and full heights so the 3D stays visible and changes while a value is dragged.

Look: dense, 13 px, label left and value right in tabular figures, 28 px rows on a computer and 44 on a phone, hairlines between
sections, sections that fold. Values can be dragged, typed and reset by double click. Not a settings page: every control
changes the 3D at once.

Read `apps/web/src/scene` on `origin/claude/release` (timeline, simulator, layers, MountEditor, SensorPanel, AgentCard,
ScaleBar, NavigationChoice, draw) and keep **every** control that exists today reachable. Then sort what belongs in expert:

- **View**: Real, Mesh and Model layers, each with a switch and an opacity; wireframe; wall cut height; lens; perspective or
  flat; Top, Front, Side; Map or Blender mouse; grid and scale.
- **Measure**: point to point, height, area on the floor, with the numbers in the 3D.
- **Time**: exact date and time, speed, step, compare two dates (a draggable split in the 3D, using the dated models).
- **Selected camera**: position, direction, lens, delay, frames per second; move and turn it, with Undo.
- **Selected scan**: date, length, coverage, triangles, texture size, alignment error; move and turn it, delete.
- **Simulate**: selected object's size, position, turn; robot, speed, run time, show collision shapes.
- **Improve**: method, area, price and minutes. **Export**: GLB, USDZ, PLY.

Selecting a thing in the 3D fills the panel with that thing. Keep it truthful: use real triangle counts and sizes from the
loaded models; invented values must be plausible. Make View, Measure, Time compare and Simulate really work.

`prototype/CONTROLS.md`: a table of every control, where it now lives, and whether the real app already has it (file) or it would
be new. This is what the build will be planned from.

## Also

- Vendor three.js 0.180.0 and the meshopt decoder in `prototype/lib/`; no network requests at all.
- Minimal text still holds: labels, values and units only. No helper lines.
- A real scan is ragged: judge both on Office too.
- Hash names add `#timeline` (opened) and `#expert`, `#expert-simulate`, `#compare`, `#measure`.
- Same size checks as before; new screenshots of the three timelines at rest, open and zoomed to one evening, and of expert mode,
  at 1440x900 and 390x844.

Done when: all of the above works by mouse, touch and keyboard with no console errors, no overlap at the seven sizes, and you have
looked at every new screenshot and would defend it next to a professional tool.
