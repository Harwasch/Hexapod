# Roadside review

I judged the actual page at 1440 × 900 and 390 × 844. The page captures show the page controls and the WebGL canvases. I also orbited to the back, the bank, the truck, the workers and the inlet. The first two sets use preview lighting.

## Rounds

1. The detailed crew was slow to draw, the shadows repeated its full geometry, the log looked smooth, the verge was sparse and the truck filled the foreground. For the first handoff I simplified the distant clothing and projected the shadows from jointed shapes.
2. The first pictures showed spindly trees, bare gaps between grass clumps, smeared wing walls, a cool road surface and little visible litter. Added a flaring trunk and new sprays, annuals, separate wall projections, worn grey pavement, wet debris and a March pool.
3. A reviewer saw the pictures without notes. The five problems in order were repeated flower spikes and fans, stiff arms and matching bags, stretched bark and abrupt roots, clean vehicle surfaces and cones, and a raised-looking grate. Close views still looked cartoonish. I changed the spikes to whorls of florets, used the creek’s curved leaves and grass sprays, articulated the reaches independently, modelled different folded bags, planted around the root flare, weathered the cones and added a sloping collar around the grate.
4. The road took too much of the block, the equipment drew attention away from the finished verge, the inlet litter was scattered, the far flowers were costly and the moving tools needed a clearance check. Moved the shoulder and verge 80 cm, resurveyed, kept the truck to July and put a single worker among the flowers with swallowtails. Checked the actual tool vertices, moved the log to Simulate and shortened its branch.
5. The wide view lost some petal coverage, March needed a clearer tyre and snagged film, the distant tool was still full-size and the coverage shader was expensive on the ordinary timeline. Adjusted the debris, made an auxiliary range of triangle indices for the long view, simplified the tool and split out plain daylight. Comparing page screenshots with and without the daylight shader gave identical PNGs for Today, July, phone and close.
6. The second set showed a loss of flowers and weeds at full view, ragged crowns, an overprominent road, a bare cut bank in July and a smooth soil section. I kept more petal and seed-head facets in the distance, changed the oak silhouette, broke up the shoulder with grass and aggregate, added raked strips, boot impressions, stubble and shoots, and carried the pipe through a gravel trench. A meadowlark now turns its head on the sixth post. The hand scan also needed its own closed route on the bench once the road moved. Added a test that reproduced the failed walk, then checked both directions of the new route.
7. Another fresh reviewer found the miniature convincing from a distance and cartoonish at close range. The five concerns in order were detached-looking oat heads and paper flowers, light gaps under rocks and roots, soft bark and concrete, the cab and crew, and the inlet. I joined seed branches to their stems, curled and shaded individual poppy petals, baked local contact darkening under stones and roots and added close-range grain from the CC0 scans. I also broke up the window reflections and varied the inlet rocks.
8. An independent check of the seven requested views found the worker and vegetation mildly cartoonish up close. The five issues were fan-shaped oats, stiff posture and ridges on the helmet, angular flowers, a sharp edge to the mown area and flared tree bases. The new oats have separate crowns, seed-bearing culms and a common lean. Each poppy has its own tilt and degree of opening. Short grasses and annuals grade into the clear strip. The oak butt follows the sampled slope. The worker shifts weight over the front boot, turns through the shoulders and wears narrower sleeves and a lower-profile hard hat. A check on the joint matrices caught overextension at the knee, corrected by lowering the resting pelvis.
9. The preview still showed blocky yarrow, too much dark earth under the oaks, gaps between oats and rail, matching film caught on the beam and a cropped front edge at dusk. I added small rays around the yarrow disks, filled gaps around roots, grew a narrow band of oats through the posts, let the three bags hang differently and pulled the evening camera back. In Simulate, the inspection camera initially stayed at its original elevation while the machine crossed the slope. It now shares the body height, as do the marker and grip points.
10. The round-nine reviewer saw a detailed diorama at full view. The worker still looked mildly cartoonish up close. The five issues in order were angular arms and glove shape, kinks in branches and roots, flat flowers and parallel grass, similar sacks and path texture. I changed the reach and elbow line, modelled the trigger under the index finger, separated the knuckles, rolled the sleeve and added safety glasses. Curved limbs still pass through their original fork sockets. I rounded the root flare, bent the standards and wings on the lupines, varied the direction in which the oats lean and gave the filled sacks different compression and sag. A check with the shadow pass disabled confirmed it contributed at the boots and along the worker's cast shadow. I deepened that shadow a little.
11. Round ten still drew criticism for the oak joints, figure and bag, bristly vegetation, bright ground and uniform road equipment. I unwrapped the oak rings across a split UV seam, gave the worker a longer reach and a narrower, more loosely hanging bag, softened the spring grass, weathered the July paint and shifted the cones. The maintenance strip now has a path of crushed gravel, earth and short straw breaking up the grass.
12. The notes on the second set asked for stronger colour at phone scale, more pale litter, drier straw, detail around the road repairs and a real edge to the cut pipe. I grouped spring flowers by species, added a second layer of stems, added 61 pieces of March litter, lightened the straw, patch-repaired the asphalt, scattered leaves by the posts and modelled the sawn wall and its bed. The preview revealed two openings. The texture coordinates ran along the cut twice, once per row of vertices. A check using the modelled bore centre and the aggregate beneath it reproduced the mismatch.
13. The independent round-twelve reviewer could follow the cleanup story on a phone and found the close-up game-like. Their top five were uniform purple spikes and tidy bands, the figure and bag, the oak joins, soft ground and the back of the beam. I scattered lower flower heads across a wider contour with separated wings, buds and gaps around taller individual stems. I restored the round-nine close view and reach, gave the bag a pinched top and curved hanging profile and tapered each limb out of a wider socket on the trunk. The cut now uses one coordinate per station across the two rows.

    A fresh reviewer of the third set described a naturalistic scale diorama in the wide and phone views, a textured 3D simulation up close and no cartoonish look at either distance. The remaining concerns in order were repetition in the petals, the sculpted hands and bag, the root flare, the beam edge and soft ground textures.

14. The last notes approved the full view, colours, March and the pipe. The final March, Today and phone page captures match the third set byte for byte. In a close orbit, simpler groups among the modelled flowers showed up as flat sheets and purple blades. I split those groups into their own part. The wide view still gets the mass of colour along the contours. Close views have fewer plants, all with cupped poppy petals, whorls of lupine florets or separate yarrow heads. July gained patches of new growth among cut stems.

## Page captures

[March](final/march.webp) · [July](final/july.webp) · [Today](final/today.webp) · [Phone](final/phone.webp) · [Evening](final/evening.webp) · [From behind](final/reverse.webp)

[Worker](final/close.webp) · [Verge](final/verge.webp) · [Meadowlark](final/bird.webp) · [Work truck](final/truck.webp) · [Blocked drain](final/blocked.webp) · [Open inlet](final/inlet.webp)

The [half scan](final/scan.webp) shows the page at 50.11%. [Simulate](final/simulate.webp) uses the current page. [After collection](final/after.webp) shows the same scene after calling `sim.restore` with all 24 sites marked complete. This checks the data for the planned job without adding controls for it.

At the closest orbit the gloves, the bag folds and the joins between oak limbs still show facets. The ground softens near the camera. On zoom the reduction in flower density is visible when the distant groups drop out. The July bank is still mostly brown with the first green in scattered patches.

## Rebuild and geometry

The [rebuild instructions](../../../scripts/places/roadside/README.md) cover the asset inputs and the grid. Two full, seeded Roadside builds matched byte for byte across all ten files and the survey. A separate Creek rebuild using the shared tools matched its ten shipped files and survey as well. Both geometry checks passed.

| State    |    Triangles |   Mesh bytes | WebP bytes |
| -------- | -----------: | -----------: | ---------: |
| March    |      135,900 |      484,023 |    600,100 |
| July     |      132,174 |      459,734 |    581,054 |
| Today    |      190,688 |      645,865 |    635,536 |
| Evening  | Shares Today | Shares Today |    510,140 |
| Simulate |      199,050 |      665,033 |    643,220 |
| Gear     |       51,908 |      141,691 |          — |

The ten assets total 5,366,396 bytes. The place module and survey add 74,810 bytes before bundling. The triangle counts include both detail levels.

In the exported mesh the log leaves a 0.80 m gap beside the closed shoulder and 1.43 m before the bank. In a route test the smaller machine took the near gap and the larger one used the far side. Moving the log 27 cm towards the shoulder made the smaller machine take the far side too. The checks also cover planted feet, grip transforms, tool sweeps, the clearance of the start and drop from the crew and patrol route, and the alignment of the pipe with the cut face.

I compared built copies of the starting commit (`82945b0fd`) and final source in one local Chromium session. The [comparison script](../../../scripts/places/shared/pixels.mjs) advances a fixed frame after loading the assets, checks each canvas has content and compares width, height, painted pixel count and SHA-256 of the raw RGBA bytes. All 84 comparisons matched across 12 places, including Creek. They cover scan, live, evening, Simulate and three dates. The page navigation lies outside the canvases.

I ran each of the four current Simulate jobs at a 1/30 s step in all 13 places. All 52 reached `done`. Each of the original 48 matched its previous step and completion counts.

## Rendering cost

I first isolated drawing costs on Creek, where the performance concern arose. These were short software WebGL diagnostics with a pixel readback after every frame, so the absolute times differ from the page benchmark. At desktop size the unchanged view took 796 ms and 698 ms in the runs bracketing the experiment. Suppressing the cast's stencil shadows gave 415 ms. Omitting plant groups gave 235 ms. Scissoring all draws to one pixel gave 111 ms, and skipping draws gave 27 ms. The work in covered pixels and the repeated crew shadow draws mattered more than the raw triangle count. The narrower viewport was particularly noisy on this shared host.

In the shared renderer, ordinary views with no ragged edge, wipe or coverage transition skip the boundary noise. Roadside also supplies simpler shapes for shadow projection, alternate index ranges for the long view and a small shader for plain daylight. Coverage and paint use the main geometry. The close view keeps the full detail of each modelled plant and omits the distant flower groups. Creek uses its original geometry throughout.

I measured the animated Today timeline on the whole local page in Chromium 153.0.8010.12, ANGLE SwiftShader software WebGL, DPR 1 on an Intel Core Ultra 9 285H pinned to CPUs 2 through 5. Each trial used a fresh browser, six warm-up frames, then 30 animation frame intervals with 30 verified draws. I alternated which place ran first in three pairs. The comparison uses the median of those three mean intervals for each place. The smaller viewport is a browser window on the same computer. The phone hardware target remains unverified.

| Viewport   | Timeline canvas | Roadside trials in ms/frame | Roadside median | Roadside fps | Farm trials in ms/frame | Farm median | Roadside / Farm |
| ---------- | --------------- | --------------------------: | --------------: | -----------: | ----------------------: | ----------: | --------------: |
| 1440 × 900 | 1440 × 587      |         62.22, 83.89, 55.55 |        62.22 ms |        16.07 |     60.00, 57.22, 66.66 |    60.00 ms |           1.04× |
| 390 × 844  | 390 × 477       |         77.22, 83.33, 83.89 |        83.33 ms |        12.00 |    96.66, 90.00, 104.44 |    96.66 ms |           0.86× |
