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

(none yet)
