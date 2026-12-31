# Three routes to a simulation-ready room: the agent's side

One saved room, LR4, rebuilt three ways. Harrison approved it on 2026-12-31. This covers routes A and C.
The thread "Learn from SpAItial's 3D reconstruction" prepares the scan, runs B and scores everything.

| Route | Input                                | Agent                 | Extra tools                           |
| ----- | ------------------------------------ | --------------------- | ------------------------------------- |
| A     | photos, depth, cameras, finished GLB | Claude Code, Opus 5.6 | none beyond today's check and propose |
| B     | same                                 | none (FIRE3D)         |                                       |
| C     | same, plus FIRE3D drafts             | same as A             | `fit`, `paint`, `overlaps`, `physics` |

A and C get the same photos, 90 minutes, model, effort, Blender, Python packages and starting prompt. C's prompt adds only
a short list of its optional tools and what they do. Run two builds per route. If time allows, also run C without
the drafts and omit any mention of them from the prompt.

## Builder rounds

Both routes use one sandbox and one deadline. After a successful exit, continue the conversation with the time
remaining and ask the builder to compare against training photos, improve the worst mismatch and keep `room.glb`
valid. Session files live only in the sandbox's temporary home. If there is no saved session, start fresh on the
same workspace. After a nonzero exit, wait 60 seconds and retry up to three times in a row. A success resets the
retry count. Start no round with less than three minutes left. Stop after three consecutive rounds under 60 seconds
each. These limits apply to retries too.

## Rules

- **Nobody building or running A or C sees LR4 before C is frozen** (a tag). Tools are developed on simulated rooms only.
- **The final test's hidden photos never reach this machine folder.** We get only allowed ids. No code looks for others.
- **No live place, no app change, no production read.** Everything works from one local folder.
- Photos go to Anthropic through Claude Code under Harrison's account, and nowhere else. No GitHub, no public host, no Modal.
- No size caps: a GLB in the scan's axes and metres, +Y up.

## Input folder

`room.json` lists `frames`: `id`, `image` (JPEG path), `depth` (uint16 mm, PNG or raw with size, 0 = missing), `pose`
(camera to world, the kit's `[x,y,z,qx,qy,qz,qw]` and axes) and `fx fy cx cy` in image pixels. Beside it `scan.glb` and,
for C, `drafts/*.glb`. The loader refuses missing files, non-finite poses and a frame whose depth disagrees with `scan.glb`
by more than 10 cm at the median, because that means the axes are wrong.

## Output

`room.glb`: one node per object, named, plus one shell. Node extras: `class`, `movable`, `material`, `massKg`,
`massSource` (`estimated` unless measured) and `collision` (names of convex child nodes, or `static`). `room.json` beside
it repeats these with the time used, tool log and versions. Its `run` block gives each round's duration and exit code,
the stop reason and the status of the last file. Chat content stays out of the report.

Keep the latest judge-accepted version as `room.glb`, falling back to the builder's valid final file or the static
scan. Separately save the builder's final file as `last.glb` if valid and report whether it matches `room.glb`
byte for byte. Missing or invalid final files are reported and skipped.

## Tools for both routes

- `check`: renders the model at the training photos. PSNR, LPIPS and depth error, with side-by-side pictures.
- `propose`: a separate judge process scores the model on its own quarter of the **allowed** photos (`agent.held_split`'s
  rule). It keeps a version that gains beyond noise on one metric and loses on none, exactly as the live judge does. It
  returns totals and the worst regions, never the photos. As in the live judge, each proposal on either route can return
  up to three 3D bounding boxes of held-out depth points near the worst grid cell in each selected view. The builder's
  sandbox can't read the judge's folder.

## Tools for C only

Each one works on named objects, writes a new file and never overwrites, prints a short JSON result, and refuses instead of
guessing. Each call is appended to `tools.jsonl` with the training scores before and after.

- `fit NAME`: moves, turns and (optionally) scales an object onto the measured depth. Robust point-to-plane on points from
  frames that see it. Points belonging to other objects or the shell are left out. Reports the median distance before and
  after on depth pixels it did not use, and how much of each side was observed. Keeps the old pose if that distance doesn't
  improve. An axis nothing observed stays put and is named.
- `paint NAME`: bakes a texture from the real photos. A photo counts only where the object is the nearest surface, seen at
  a fair angle and in focus. Brightness is evened out between photos. Texels no photo saw are filled from nearby colour and
  recorded in an `unseen` mask, with the share reported.
- `overlaps [--fix]`: pairs that sink into each other or the shell by more than 5 mm. `--fix` moves movable objects by the
  smallest shift, 5 cm at most, and only if the fit to the depth stays within its noise.
- `physics`: convex collision shapes (CoACD), then 3 s in MuJoCo with gravity. Reports per movable object how far it moved
  and tipped, what holds it up, and what is left overlapping. Stable means under 1 cm and 2 degrees.

## Done when

1. Each tool passes alone on simulated rooms with known truth (`tools/live/sim`), with numbers in the report:
   `fit` from 10 cm and 10 degrees off, on a box-like, a thin-legged and a half-seen object; `paint` against photos it didn't
   use; `overlaps` on planted 1, 3 and 8 cm overlaps, the last refused; `physics` on a stable, a floating and a tipping
   object. A wrong or impossible input is refused, with a test for each.
2. A 10-minute dry run of A and of C on a simulated room ends with a valid `room.glb`, stops on time, and can't read the
   judge's folder (tested from inside the sandbox) or the network beyond Anthropic.
3. ruff, mypy and pytest pass for the new folder. Existing kit tests still pass, and the kit's published files are unchanged.
4. Then tag `room-tools-frozen`. A later change means a new tag, and any LR4 build made before it is run again.
