# Plain-English missions

**Proposed 2026-12-30. Not approved: don't build yet.** Safety fixes come first. Clickable version:
https://claude.ai/artifact/VYoQYYmpYfXPTex4qZ42KT (section "say it in plain English").

Harrison's examples: "scan my entire property" when the phone scan sees little, and "scan the northwest corner of the
factory".

```
sentence -> language model -> outline on a map -> person confirms -> flight software
            before take-off   from known shapes   drags or slides     every metre and photo
```

## Rules

- The model picks candidate ids and simple edits (corner, side, except, lower height, order). Code makes the geometry.
  It never writes coordinates, routes or sticks, and can only tighten a limit.
- Nothing flies before the person has seen the outline, what it skips and the batteries, and slid to take off.
- In flight a sentence may shrink the area or change the order. Anything bigger needs a new confirmation.
- Unclear means one question, answered by a tap. No match means draw it. Never guess.
- No internet: draw the outline by hand. The flight itself never needs the model.

## Where the outline comes from, first match wins

1. An earlier scan of the place.
2. County parcel (`POST /api/v1/public/parcels/near`; California only, 40 counties cleared). Assessor mapping, not a survey.
3. Building outline or an uploaded floor plan.
4. The person draws on the aerial picture or walks the edge with the phone.

The spin scan has no true north. Compass and GPS give a first guess, the person lines it up in one drag, and the drone
stays inside by at least the measured error. Compass "northwest" on a floor plan uses the plan's north, not the phone's.

## What exists, and what doesn't

- `services/land_selection.py: interpret` already grounds a sentence in candidate ids and can ask back. It knows select,
  union and corridor only.
- `ScanSpace` has one outline and the launch must be inside it. Needed: what to scan, and where it may fly.
- `Volume` stops at 350,000 cells of 16 cm, about 1,430 m³ or 500 m² at 2.8 m. Needed: a map in tiles.
- `Survey.observe` skips rays with no return, so open sky stays unknown and closed. The floor is one flat height. Needed: an
  outdoor mode with a high pass, slopes, wires and trees.
- One launch spot. Needed: several, each in sight of the person (US rules; the beyond-sight rule isn't final as of
  December 2026). DJI caps phone-controlled flight at 60 m.

## Order

Safety fixes; indoor sentences; two outlines and a tiled map (factory corner); outdoors.
