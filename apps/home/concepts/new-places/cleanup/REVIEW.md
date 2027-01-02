# Site clean-up review

I looked at the three dates on the page first, including the 390 px and 300 px layouts. The detail views use the same timeline and meshes with a closer orbit. I also checked the back of the site, Live at evening and Simulate. The [builder notes](../../../scripts/places/cleanup/README.md) give the dimensions and rebuild commands.

## Rounds

1. In the [first set](first/), the strongest problems were the even red masonry, stretched rust on the tank, pleats in the sheeting, broad smooth lawn and rigid hair behind the helmet. The wall now has pale recessed beds, a sooty band, salt bloom and stains below the sills. The tank has staggered courses of welded plate. I put two drums on chocks and added a drain, pallet, broken glazing and damp patches. I replaced the single cover with two pieces of sheet, planted the meadow in overlapping drifts and tucked the hair up under a nape band.
2. At phone width the fence and a support obscured the operator. The sheeting still formed sharp peaks, the steel looked freshly sorted, the well posts looked wooden and the water reading obscured the technician in the evening. I opened an access panel with a drop chain, reshaped the soil heaps, added hold-downs, varied the stock and put the reading on the far post. The well has a steel hinge and catch, base plates, anchors and reflective bands. A second worker handles a brick beyond the exclusion fence. The clearance check caught a 12 mm incursion into the slab by the hem. I lifted the hem and checked the packed geometry again.
3. A fresh reviewer read the restoration story at full size and saw a game miniature on the phone. The close plants and workers looked cartoonish. They ranked the transparent wall and tree in reverse first, then stiff grass and repeated flowers, soft plastic sheeting and identical bags, stiff poses and mittens, and matching labels and grain on the drums. The site now opts out of the room cutaway for those surfaces. I rebuilt deer grass with bending stems and small branching heads, varied petal angle and height, and added buds. The bags have different fill, puckers, lengths and tints. The folds pull towards separate weights. Each drum has a rolled rim and its own wear. The technician grips the upright bottle with a separate thumb and four fingers, and the two workers shift weight and turn independently.
4. In the [second set](second/), the lighter staked trees fit the elapsed time much better. The grape stops below the crown of the arch, exposing the chipped sill, coping and bird. The same brick and pier seeds run on each date. At this scale the near side of the well still loses the bird against the meadow, the last few centimetres of the glove are hard to see, the sacks lack surface detail, the monitor looks new and the open path loses texture on the left. The new tests measure the bounds of both pairs of boots, the brick and all instruments at 30 samples per second, and check the tops of the saplings against the ground at each trunk.
5. I compared the three restored places at the same camera defaults on the 1440 × 900 page and at 300 px wide. The light now reached the front of the wall, but the yard caught too much of it. The mown area still looked broad on the left, the paint on the sleeve looked stretched, the cooler highlights were clipped and a few of the sapling crowns broke into specks on the phone. I reduced the slab highlights and the lid reflectance, brought grass closer to the curve, divided the long sleeve faces so they get their share of texture area and adjusted the leaf spread on the shorter trees. The four guard and well surfaces use chips as geometry around the foot and rim. The bird on the coping is a mourning dove. A smaller meadowlark perches on the near post.
6. The [full bake](third/) kept the cut, the path, both workers and the two different birds. The independent reviewer described a weathered scale model on desktop, a more toy-like miniature on mobile and a game at close range, particularly in 2025. They could follow the restoration at all sizes. Their five concerns were the piping and sacks around the cover, rigid tool grips, ribbons of grass and bands of colour, pebbles on the sides of the section and the blank placards and clean tape. The scan was stopped at 0.50010 of the joint flight and walk.
7. The last notes called out the scattered dark courses in the half scan, the side of the pier, loose leaves in the window, round saplings and large flat blooms. The wall has one index range. The depth and paint passes already used the same geometry. A regression test on the packed UVs found **620 front triangles** whose rectangular face bounds missed every pixel centre on at least one axis of the 1024-square coverage image. A seven-texel box chart had only three texels between its gutters for three faces. That is half a coverage pixel per face. The scanned masonry now has 16 × 8 texel charts, leaving a 2 × 2 coverage footprint for each face. With the same flight, walk, depth bias and 0.50010 scan fraction, the courses filled in cleanly. The test found **zero** misses.
8. I wrapped mortar joints around the pier, constrained the vine to the two sides of the opening and moved the dove to the middle of the coping. Saplings have different lateral growth, sparse shoots and leaders. The path runs through the west edge. The first smaller blooms lost too much colour at 300 px, so I kept the extra heads and opened the petals a little. I also narrowed the straps over the stockpiles, stitched the weights, adjusted the grip and elbow arcs, tapered the straw and broke up the boundaries of the drifts.

The reachability test starts at the common job origin with a 0.30 m radius. A four-neighbour search checks the intervening half steps against closed cells and all five packed equipment boxes. It reaches the crate, destination and all three pickup points. It can approach the collection basket and all inspection targets to within a grid cell of contact without entering them. Separate tests run all four jobs to completion.

## Final measurements

The [final images](final/) use the shipped geometry and Cycles bakes. The two independent completed builds matched on the ten files below and on the survey, byte for byte. A discarded scratch attempt had two overlapping jobs after a terminal interruption. Both stopped before the successful comparison in a new cache. The separate Creek and Roadside builds matched their shipped models and grids.

| State              | Triangles including distance ranges | Mesh bytes | Image bytes |
| ------------------ | ----------------------------------: | ---------: | ----------: |
| 2023               |                             109,115 |    123,941 |     490,568 |
| 2025               |                             113,107 |    152,981 |     512,720 |
| Today              |                             194,968 |    660,000 |     639,788 |
| Evening            |                        Shares Today |            |     556,926 |
| Simulate           |                             195,008 |    658,064 |     643,184 |
| Cast and equipment |                              55,522 |    142,320 |             |

The model folder totals **4,580,492 bytes**. The grounding check examined 327 sites in 2023, 260 in 2025, 3,113 today and 3,057 in Simulate. It measured the three sapling tops at 2.84, 2.69 and 2.15 m above their planting points. It also checked that the opening between the jambs is clear of the vine.

### Frame time

I used the [shared timing script](../../../scripts/places/shared/timing.mjs) on the local page with the Today timeline animated. Chromium 153.0.8010.12 used ANGLE SwiftShader on an Intel Core Ultra 9 285H, CPUs 2 through 5, DPR 1. Each of three pairs used six warm-up frames and 30 timed animation intervals with 30 draws per place and viewport. I alternated the order. The ratio compares the medians of the three mean intervals.

| Browser viewport | Canvas     | Site clean-up trials in ms/frame |    Median |   FPS | Farm trials in ms/frame | Farm median | Ratio |
| ---------------- | ---------- | -------------------------------: | --------: | ----: | ----------------------: | ----------: | ----: |
| 1440 × 900       | 1440 × 587 |              75.56, 79.44, 74.44 |  75.56 ms | 13.24 |     72.22, 75.00, 82.22 |    75.00 ms | 1.01× |
| 390 × 844        | 390 × 477  |            113.33, 92.22, 120.00 | 113.33 ms |  8.82 |  117.22, 109.44, 109.44 |   109.44 ms | 1.04× |

The smaller browser window ran on the same computer. The 30 fps target on a physical phone remains unverified. At this width, the hands and sample line are still hard to distinguish. The close view shows them better. The shortest grass and some stalks show their flat edges at grazing angles.

### Existing places

The [pixel comparison](../../../scripts/places/shared/pixels.mjs) built private copies of `e250445d7` and the final worktree. All 91 canvas comparisons matched in Chromium, including Creek and Roadside. For each of 13 places I compared the dimensions, painted pixel counts and SHA-256 of the full uncompressed RGBA buffer in scan, live, evening, Simulate and the three date views.
