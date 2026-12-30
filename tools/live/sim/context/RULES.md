# How to fill Atlas's context window: tests and rule, written before the first paid picture

Limits: 80 submissions, $3.20, simulated rooms only, every asset deleted and confirmed gone.

## What counts as right

Per moved object the scorer says new / old / both / missing / unclear. RIGHT = "new" and at most 15 cm from its true place. Everything else is wrong.
A picture is right when all its moved objects are right.

## Noise (test 1)

SSSSLLLL four times on two layouts.

- If verdicts differ between repeats of one layout, one picture per variant is weak evidence: a difference of one layout is then not a result.
- Spread s = the largest within-layout range (max minus min) of each number (LPIPS and PSNR, whole and changed area).

## Picking a winner within a test (paired per layout, the same photos otherwise)

1. More layouts right wins, if ahead by at least 2 of 4 layouts, or by 1 when repeats in test 1 never flipped.
2. Otherwise compare the median paired difference in LPIPS of the changed area. It decides only if larger than s and of the same sign in at least 3 of 4 layouts.
3. Otherwise the same with LPIPS over the whole picture (it also catches damage where nothing changed).
4. Otherwise a tie. A tie goes to today's recipe if it is one of the tied, else to fewer photos.
   I look at every picture. Where my eyes disagree with the scorer I say so and show it; I do not silently change a verdict.

## Tests

1 repeatability: SSSSLLLL x4 on base-1, base-2.
2 order: LLLLSSSS, LSLSLSLS, SSSSLLLL on base 1-4.
3 mix, hard case: SSSSLLLL, SSLLLL, gaps (LLLL plus only scan photos that add target surface no live camera sees, by geometry), LLLL on hard 1-4.
Extra question: does "gaps" still pick the close scan photo of the moved object? Report it.
4 count, big room: 4, 8, 16 photos, half live, on big 1-4.
5 depth of live photos: exact, estimated, estimated with one scale per photo, on base 1-4. Exact is a ceiling, not a candidate.
6 earlier live photos: SSSSLLLL against SSPPLLLL on earlier 1-4.
7 today's recipe (production: up to 16 photos, half live, scan first, live last) against the recipe assembled from the winners of 2-6, on fresh 1-6, never looked at before.
The new recipe replaces today's only if it wins by rule 1 with 6 layouts (ahead by at least 2) or by rule 2 or 3 with the same sign in at least 5 of 6, and is not behind in layouts right.

## Stopping early

Layouts run in order 1 to 4. A test stops after 3 layouts when the result cannot change by rule 1 and all three agree. A variant that is wrong on the first 3 layouts while another is right on all 3 is not drawn again.
If tests 1-3 show that a later test should be set up differently, it is changed, with the reason written below, before its first picture.

## Changes made after the first paid picture

Written after tests 1-3 (34 pictures) and before any picture of the changed tests.

- Results so far, layouts right: order LLLLSSSS 0/4, LSLSLSLS 0/4, SSSSLLLL 1/4. Hard mix SSSSLLLL 1/4, SSLLLL 1/4, gaps 1/4, LLLL 4/4. Repeats never changed a verdict.
- Why change: a scan photo that shows a moved object at its old place tends to put it back, often as a second copy. Tests 4-6 were built around half scan photos, which test 3 rules out. LLLL alone invents furniture where no live camera looks.
- 3b "strict" on hard (and wherever it differs from LLLL): scan photos that add target surface no live camera sees and show almost none that a live camera sees, by geometry, from a realistic walk of scan photos, then LLLL. It beats LLLL if it has as many layouts right and lower LPIPS in the unseen part in at least 3 of 4 layouts.
- 4 count: LLLL, LLLLLLLL, and today's SSSSSSSSLLLLLLLL on big. Exact extra scan counts are no longer asked.
- 5 depth: LLLL instead of SSSSLLLL.
- 6 earlier: PPLLLL, SSPPLLLL, SSSSLLLL.
- 7 unchanged in design. The new recipe is written here before its first picture.
- The invention number (LPIPS where no live camera looks) is added for every picture. It joins rule 3, it does not replace it.
- "strict" allows a scan photo to show at most 5% of the target surface a live camera sees. Picked from geometry alone before any picture. By the simulator's truth 1 of the 11 scan photos it picks on hard still shows an old object (hard-4).

Written after 56 pictures, before tests 6 and 7.

- 5 depth stops after 3 layouts: exact, estimated and scaled are all right on all 3, and closer to each other than one repeat to another.
- 6 adds "strict+pgaps+L4": earlier live photos where they add surface no current camera sees, then scan photos that show almost nothing seen by either, then live. SSSSLLLL is drawn on 1 layout (nothing in it can show the change) and SSPPLLLL on 2, to stay within 80.

Written after 66 pictures, before test 7 and before looking at any fresh room.

- Layouts right: strict 4/4 and PPLLLL 4/4, strict+pgaps+L4 3/3 (on earlier-1 it picks the same photos as PPLLLL), SSPPLLLL 0/2, SSSSLLLL 0/1. 4 or 8 live photos, or today's 8 + 8, are all right on big 1-3 with 8 live cameras, a tie, so the number of live photos stays today's: up to 8.
- The new recipe for test 7 is "strict+pgaps+L8": strict scan photos, then earlier live photos for surface no current camera sees, then up to 8 live.
- Today's product keeps no earlier live photos. Where the recipe picks any, "strict+L8" is drawn as well while pictures remain, to show what the recipe does without them. It does not count in the verdict.

Written after test 7 (78 pictures): today 1/6 layouts right, the new recipe 6/6. The last two pictures are "strict+L8" on fresh-4 and fresh-6, the two rooms where no current camera sees the moved object.
