# New places for the home page

Six more places for the 3D line at the top of `apps/home`, in this order:

| Order | key         | Name on the page | What it shows over time                                            |
| ----- | ----------- | ---------------- | ------------------------------------------------------------------ |
| 1     | `creek`     | Creek            | giant reed chokes it, people clear it, natives and water come back |
| 2     | `roadside`  | Roadside         | litter and a blocked drain, then a clean verge in flower           |
| 3     | `cleanup`   | Site clean-up    | a contaminated works emptied, taken down, then a green field       |
| 4     | `plantroom` | Plant room       | bare concrete, pipes and cables, then closed up and running        |
| 5     | `hillside`  | Hillside         | dense brush up to the trees, thinned, then grazed and open         |
| 6     | `park`      | Park             | trampled and littered, then loved and full of people               |

The creek comes first, alone, and sets the bar. Stop and hand it in before starting the others.

## The feeling

Pro-human and pro-earth. The place is the hero, then the people who care for it. Machines are tools in
the background, never the subject. Wonder, not worry: the "before" is honest, not ugly for effect.

The owner called earlier models "kind of cartoonish" and asked for better models and textures. So the bar is a
museum-grade physical model photographed in good light:

- Real dimensions, real construction, real plants that a field ecologist would recognise.
- Nothing perfectly straight, clean, evenly spaced or evenly coloured unless it is so in life. No clones
  side by side: at least 5 variants per plant, varied in scale, lean, age and colour.
- Materials from CC0 scans (Poly Haven, ambientCG), blended by wear, damp, dust and slope. No flat colours on
  anything larger than a hand. No saturated toy colours. Record every source in `SOURCES.md` here. Nothing
  that isn't CC0 or made by you. No real brands, logos, agency marks or place names.
- Light: one low warm sun plus sky, baked in Cycles with enough samples and denoised; soft contact shadows
  under everything; no black holes and no blown whites.
- Silhouette: the outline against the page's near-black background must read in one glance at 300 px wide.

## The places

All are about 13 x 12 m in life, scaled by `k` into the same 5 x 4.6 box as the others. x = 0 and y = 4.6 are
the tall sides that fold away when the eye goes behind them, so put banks, trees and structures there.

**Creek.** A small California stream crossing the box on a diagonal S, 0.4 m deep, clear water over cobbles,
cut banks with roots. Dates `2024`, `2025`, `Today`.
2024: giant reed (_Arundo donax_) 5 to 7 m tall, cane clumps on both banks, water barely visible, flood litter
caught in the canes. 2025: reed cut to treated stumps, cane chipped to mulch, coir wattles and jute on the
banks, willow stakes, flagged seedlings in tubes, the water open. Today: arroyo willow, mulefat, a young
cottonwood, sedges and rushes at the edge, California poppies, a heron in the shallows, tubes mostly gone.
Cast: one person planting, one carrying a tray of seedlings from a wheelbarrow, the heron, dragonflies.

**Roadside.** The shoulder of a two-lane highway: asphalt with edge line and rumble strip, W-beam guardrail on
wood posts, gravel, a drain inlet and culvert end, a planted bank up to a wire fence and oaks.
Dates `March`, `July`, `Today`. March: cups, bottles, bags, a tyre tread, a cardboard box, tall dry weeds, the
inlet blocked and ponding. July: cleared, inlet open, filled bags by the rail. Today: native grasses and
flowers. Cast: two people with grabbers and bags behind a cone line and a parked work truck with an arrow
board. Everyone wears hi-vis and a hard hat and stays behind the guardrail.

**Site clean-up.** A corner of an old brick and steel works on contaminated ground. Dates `2023`, `2025`, `Today`.
2023: a rusted tank, pipe bridge and brick wall, drums on a bund, stained slab. 2025: equipment out, wall half down
and sorted by material, soil under sheeting, a fenced hot zone, an air monitor. Today: a meadow with young trees, a
monitoring well, one piece of brick wall kept with climbers on it. Cast: 2025 protective suits only where the
work calls for them; today a technician sampling the well, birds, butterflies. No radiation drama, no skulls.

**Plant room.** A basement plant room in a new building, open on two sides. Dates `March`, `July`, `Today`. March: bare
concrete with sleeves, set-out lines, a pallet of pipe. July: pipe, duct, cable tray and hangers complete and visible,
one wall framed. Today: insulated, labelled and running, wall and ceiling closed, so the earlier dates show what is
now hidden. Every pipe goes somewhere, flanges match, valves can be reached. Cast: a fitter, an engineer with a tablet.

**Park.** The corner of a neighbourhood park: a curving path, a big shade oak, benches, a drinking fountain, a
bin pair, a small play piece, planting beds, lamp post, a low stone wall.
Dates `March`, `July`, `Today`. Cast: a person picking up litter, a parent and child, a dog, someone reading.

**Hillside.** A 20 to 25 degree slope below a house deck: oaks and a pine at the top, a trail, a water tank.
Dates `2024`, `2025`, `Today`. 2024: continuous brush and French broom from the grass into the crowns. 2025:
broom pulled, lower limbs off, piles to chip. Today: separate shrubs, high crowns, short green grass and a
small herd of goats inside a portable net fence. Cast: goats, a herder, a guard dog.

## Simulate

Another branch (`claude/feat-home-simulate`) is rebuilding what Simulate shows: many tries of one job run at once in
the same place, the best plan stays, and the place is shown after the work. It draws the machines, so bake none into
`sim`. For creek, roadside, park and hillside, each place provides:

1. The work as 20 to 60 small separate parts, spread out: `litter_01`.. , `weed_01`.. (invasive plants), `brush_01`.. (fuel).
2. The same mesh after the work: those parts gone, `native_01`.. parts able to appear at the same spots.
3. In the place file, a ground height grid (cells of about 10 cm at place scale) and the cells no machine may enter:
   water, steep bank, road lane.
4. `keep_01`.. : things every try must go round, such as a nest, a sapling, a bench with a person on it.
5. 4 to 8 movable obstacles (bench, bin, cone, log) as separate parts with true min/max boxes.
6. One start spot and one drop spot for what is collected.

Site clean-up and plant room have no such job yet: give them separate movable parts, and close the cells under pipes and plant.
The jobs the page has today must still work in every new place until that branch lands.

## What to hand in for each place

The same contract as today. Read `src/twin.js`, `src/place.js`, `src/drone.js`, `src/site.js`, and
`src/places/recovery.js` and `farm.js` as examples. The Blender source of the existing places isn't
in the repo; search the machine for it for ten minutes at most, then write your own exporter.

- `models/<key>/`: `mar`, `jul`, `dec` (today), `sim` as `.mesh` + `-2048.webp`; `eve-2048.webp`; `gear.mesh`.
  `sim` is today's place with every movable thing a separate closed part with baked backs and floor beneath.
- `src/places/<key>.js`: cast on a seamless loop, cameras, sensors with believable readings, walk, simulate jobs.
  Feet don't slide, hands meet what they hold, nothing passes through anything.
- One line in `LIST` in `src/site.js`, the key in `e2e/home.spec.js`.
- Blender scripts that rebuild it, in `scripts/places/<key>/`, seeded so that two runs match.

Size: at most 200,000 triangles and 1 MB for a `.mesh`, 700 KB for a picture, 6 MB for a place. Places load
only when picked. At least 30 frames a second on a mid-range phone is the aim; say what you measured.

The engine draws opaque triangles only. Leaves, grass and netting will need cut-out edges, and water needs a moving
glint. You may add both to `src/place.js` and `src/twin.js` as opt-in features of a place, with their
depth passes, scan painting, shadows and hit tests right. Every existing place must stay pixel-identical.

Text on the page: the place's name, the dates and the short job names. Nothing else.

Out of bounds: checkout, addresses, sensors, the drone model, deploy files. Don't publish. Don't push to any
branch except the one you were given. Simulated things keep the labels they have today.

## How to work

1. Collect facts and dimensions first. Cal-IPC on giant reed, CAL FIRE's fuels reduction guide, water design standards.
2. Block out at true scale and check the silhouette in the page before detailing.
3. Render, look, list the five worst things, fix them, repeat. Judge in the page itself, not in Blender: desktop
   1440 x 900, phone 390 x 844, close up, at each date, at evening, and from behind.
4. Every third round, have a fresh reviewer that hasn't seen your notes rank what looks fake. Fix the top three.
5. Check overlaps and floating objects by script, not only by eye.
6. Run the unit tests and the home e2e, with your own `E2E_PORT` and `TMPDIR`. Heavy work runs under `heavy`.

Hand in: commit, file sizes, test results, and pictures in `concepts/new-places/<key>/`: each date, evening, scan
half done, simulate, phone, and one close-up. Name what still looks weakest.
