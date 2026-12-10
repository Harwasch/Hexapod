# Film encode

Turns rendered frames into what the player (`apps/web/src/lab/film/`) fetches. No npm
dependencies; ffmpeg does the encoding.

```sh
node tools/film/encode/ffmpeg.mjs --fetch      # only if ffmpeg is missing: official static build, sha256 checked
node tools/film/encode/placeholder.mjs --size tiny --frames ~/.cache/hex-film/frames-tiny
node tools/film/encode/encode.mjs --frames ~/.cache/hex-film/frames-tiny --no-poster
```

Real renders: `heavy node tools/film/encode/encode.mjs` (frames from `~/.cache/hex-film/frames`, at
most 4 ffmpeg jobs). It also writes the opening frame as the page poster
(`apps/web/public/lab/hillside-{wide,tall}.webp`).

## What it writes

| Path                                                               | What                                                                                               |
| ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| `apps/web/public/film/manifest.json`                               | chapters, and per crop and format the packs with each frame's byte size                            |
| `apps/web/public/film/p/<crop>/<chapter>-<phase>.<hash>.<fmt>pack` | a chapter's frames, concatenated; phase 0 every 4th frame, 1 the even ones between, 2 the odd ones |
| `apps/web/public/film/p/film.<hash>.json`                          | overlay data: per-frame cameras, robot, counters, pins, rows (`film-data.mjs`)                     |

Frames are AVIF (libaom, crf 32, 8-bit 4:2:0) and WebP (q 62). The player uses AVIF where it
decodes (Safari from iOS 16) and WebP elsewhere, fetches the chapter it is in and the next one,
coarse phase first, and on Save-Data or a 2g/3g link stops at phase 1 (12 fps).

The committed set is a tiny placeholder (120×68 / 68×120, about 2.7 MB in all) so the page and its
tests run from a clean checkout. The real encode replaces it in place: same paths, same manifest
shape. With `tools/film/timeline/out/{timeline,world}.json` present, chapters and overlay data come
from them; without, `film-data.mjs` writes a synthetic stand-in and `chapters.mjs` guesses the frame
counts.

## Sizes

Measured on poster-like 1080p stills (the engine's hillside poster, grass and sky): AVIF crf 32 is
35-38 kB a frame, WebP q 62 about 60-65 kB. A real Cycles frame has more fine detail than the
upscaled poster; allow about 1.4×.
