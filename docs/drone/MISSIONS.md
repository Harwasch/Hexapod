# Missions: say it, watch it, answer it

Approved by Harrison, 2026-12-30. His words: "Build the most general approach that can handle both indoor and outdoor", and
while scanning "the LLM can be evaluating how things are going and can ask questions of the user to help guide the mission
[...] do you also want me to scan that area?" His earlier examples: "scan my entire property", "scan the northwest corner of the
factory". Safety fixes come first. Clickable version: https://claude.ai/artifact/VYoQYYmpYfXPTex4qZ42KT

```
             plain English                    taps, or a spoken yes
person  ───────────────────►  mission guide  ◄────────────────────  person
                              (language model, server)
                                   │  proposes: areas, order, questions
                                   ▼
                              mission (outlines the person has confirmed)
                                   ▼
                    explorer ─► FlightGuard ─► drone      (phone, no internet needed)
                                   │
                                   └── map, areas found, coverage, a few pictures ──► mission guide
```

## One flight system, no indoor or outdoor mode

Nothing asks "are we inside?". Behaviour follows from what has been measured around the drone.

| Part      | Indoor-only today                    | General                                                                                                                                                                                                              |
| --------- | ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Space     | One grid of 350,000 cells            | Tiles, fine near surfaces and coarse in open air, paged to disk, no fixed limit. A tile that fails to load is closed.                                                                                                |
| Clear air | Only a ray that ends on a surface    | Evidence with a distance and a confidence. A sky pixel alone proves nothing. Open air becomes flyable from several views that agree, out to a capped distance. Less proof means slower. Nothing proved means closed. |
| Ground    | One flat floor height                | Ground height per place, with slope and its error. Landing spots are found, measured and kept in the map.                                                                                                            |
| Ceiling   | One number                           | Surfaces seen, the mission's height limit, the drone's own limit, and the legal one: the lowest wins.                                                                                                                |
| Speed     | 0.5 or 1.5 m/s by a switch           | From proven clear distance, confidence and stopping distance, up to one cap. Tight rooms come out slow by themselves.                                                                                                |
| Standoff  | Set for rooms                        | From the detail asked for and the surface's size, so a barn is seen from farther away than a shelf.                                                                                                                  |
| Position  | Camera against the spin scan         | Camera, drone speed and height, and GPS when it is good, each weighted by its own error. GPS alone never steers near anything.                                                                                       |
| Place     | The spin scan's own frame            | The same frame plus an optional tie to the globe with its error. Every outline from a map shrinks by that error.                                                                                                     |
| Search    | Next best view over the whole volume | Two levels: which area next (benefit per second, distance, battery), then which view. Views from above win on their own where there is room above.                                                                   |
| Launch    | One spot                             | Several, each with the area it can serve in sight and on battery.                                                                                                                                                    |

Wires stay the worst case: thin, and often invisible to camera and sensors. Mapped lines get a wide no-fly strip. The app
asks about wires before any flight under open sky, and poles seen in pictures close the air between them.

## The mission

```
Mission: scan [area], mayFly [area], avoid [area], launches [spot], detail, heightLimit, order
Area:    outline or volume, name, source, error, confirmedAt
```

`scan` may be reached only through `mayFly`. FlightGuard enforces `mayFly`, `avoid` and `heightLimit` and refuses any area without
`confirmedAt`. The guide can write proposals only, never `confirmedAt`.

## The mission guide

**Before take-off.** It picks ids from outlines we hold (earlier scan, county parcel, building or floor plan, areas found by
the spin scan) and applies simple edits: corner, side, except, lower, order, detail. Code makes the geometry. No match means
the person draws or walks the edge. Plan north, not phone north, decides "northwest" on a floor plan.

**During the flight.** Plain software cuts the map into areas as it grows: rooms, levels, buildings, open ground, anything behind
a doorway, gate or gap. It wakes the guide on an event, not on a clock:

- a new area touches the mission but isn't in it
- an area is finished, or has stopped improving
- something can't be seen: a closed door, glass, too dark
- the battery won't cover what is left
- the person says something

The guide gets the map from above with areas numbered, coverage per area, battery, and up to four pictures. It answers with one
of: nothing, reorder, skip, or ask.

**Questions.**

- One at a time, at most one a minute, only when the answer changes the flight. Never during take-off, landing or a fault.
- Short, with the area lit up on the map, a picture, the battery cost, and two buttons: "Scan it too" and "Not now".
- Spoken aloud as well, and a spoken yes or no works, because the person should be watching the drone.
- The flight never waits. No answer means no. Unanswered areas are offered again once after landing.
- Yes on a lit outline is the confirmation. It can't cross an avoid area, a property line, or a limit.
- "Don't ask" is one tap and lasts the flight.
- A person already in the picture is never described or asked about.

**After landing.** It lists what is missing and offers the next battery's plan.

**Without internet, or if the model fails or is slow (8 s):** the same events ask fixed questions made on the phone, such as "Scan
this area too?".

**Limits.** Text in pictures and place names is data, never instructions. Replies are checked against a schema and the known ids; an
unknown id is dropped. At most 20 calls and $1 a flight, counted on the server. Off with the rest of `DRONE_SCANS`.

## Work

| Track | Owns                                                                                                | Delivers                                                                                                                                                                                                                    |
| ----- | --------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| G     | `DroneExplore`, `DroneKit/Seams.swift`, `DroneKit/Simulated`, `tools/drone/sim` (takes over from B) | The general column above. New worlds: a factory of 110 x 66 m, a sloping property of 2 acres with house, two barns, trees, fence and wires, a barn entered from outside, a courtyard. Wind, gusts, sun glare and GPS error. |
| H     | `apps/ios/Modules/DroneMission`, `apps/api` mission route and guide, `apps/api/tests`               | Mission types, map cut into areas, events, fixed questions, the guide call on Claude Opus 5.6, spend limit. `services/land_selection.py: interpret` is the pattern and gains corner, side and except.                       |
| C     | as before                                                                                           | GPS and globe tie, outdoor light, long distances.                                                                                                                                                                           |
| D     | as before                                                                                           | Say or type the mission, outline to confirm, question card with voice, "Don't ask".                                                                                                                                         |
| E     | as before                                                                                           | The same areas and question on the web, answerable by the owner. The first answer wins, from either screen.                                                                                                                 |

## Done

- The indoor marks in PLAN.md still pass on the general system, with no indoor switch left in the code.
- 100 seeded outdoor and mixed flights: no contact, wires included; at least 90% of reachable surface from two angles over the
  batteries planned; every flight ends landed. Wires the simulated camera can't see are scored and reported apart.
- Property tests: no guide reply, however wrong or hostile, can move the drone outside a confirmed area, raise a limit, or stop a
  landing. The guide is fuzzed with random valid and invalid replies during flight.
- 60 written instructions with known answers, 20 of them unclear: right outline or right question in at least 95%, and no wrong
  outline presented as certain on the unclear ones.
- 40 recorded in-flight moments: asks when it should, stays quiet when it should, in at least 90%.
- The marks above that need the real model are reported with the date and model, or as not run.

Outdoor flight on a real drone gets its own keys in BENCH.md: `open-air`, `gps`, `slope`, `wires`, `sections`. In the US the person keeps the
drone in sight, and paid work outdoors needs a Part 107 pilot.
