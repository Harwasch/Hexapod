# Live capture

The scan is sent while it is recorded, as fast as the phone, the network and the server allow, so Stop leaves
only the last seconds to send. Measured on 2026-12-27 (iPhone, home Wi-Fi): the phone records 59 Mbit/s, sent 5
live because of fixed limits, and the same network had uploaded at about 180.

## 1. The 4K video, in pieces

`rgb.mov` is one growing file with a fragment every second. Its bytes are cut at fixed 4 MiB offsets. Piece `n`
is `[n * 4 MiB, (n + 1) * 4 MiB)` and travels in a live segment as the member `rgb.mov.part_%08d`.

- While recording, a piece is sent once the file has grown at least 8 MiB past its end (fragments are flushed).
- `finishWriting` rewrites the movie's header and index. So at Stop the phone hashes every piece of the finished
  file and asks the diff which ones are held. A piece whose bytes changed has another hash, and is sent again.
- The archive then carries, in place of `rgb.mov`, only the pieces that are not held, under the same names.
  `manifest.json` still describes the whole `rgb.mov` with its size and SHA-256.
- The worker joins the pieces in order, checks size and SHA-256 against the manifest and only then goes on. A
  missing or damaged piece is `ArchiveIncompleteError`: the phone sends a full archive, as today.
- The diff's reply has `videoPieces: true`. Without it (an older server) the phone sends `rgb.mov` whole.

Closing the movie leaves nearly all of it in place: on the simulator (2026-12-27) 16 pieces were read while
writing and only the first 2 had changed after `finishWriting`. Those go again after Stop. The test
`closingTheMovieKeepsThePiecesAlreadySent` keeps this true; it uses ready-made samples, not the phone's encoder.

## 2. One budget for everything that is sent

`UplinkBudget` (pure Swift, no Apple frameworks, tested on Linux) decides every second what to send. It has no
fixed ceiling on the total: it probes upward while everything stays healthy and backs off when something does not.

| It reads                       | Healthy                                      | Back off                         |
| ------------------------------ | -------------------------------------------- | -------------------------------- |
| Round trip of the live room    | within 1.5 times the scan's best, or +50 ms  | above it for 2 s                 |
| Reliable live messages waiting | sent within 200 ms                           | above it                         |
| Segment uploads                | succeed; goodput rises with parallel uploads | failures, 429, 503, flat goodput |
| Phone heat and Low Power Mode  | nominal, fair                                | serious halves, critical stops   |
| Unsaved work on the server     | under 1 s behind (`pressure` topic)          | above 3 s                        |
| Recorder dropping frames       | none                                         | any in the last 2 s              |

Order when there is not enough for everything: poses and shape, then small instant photos, then sharp photos with
their depth, then live video quality, then depth, then 4K video pieces. Nothing is lost by waiting: what is not
sent live goes after Stop.

- Uploads: 1 to 4 at once, up to 8 MiB each, no forced idle gap while healthy.
- Live video: 0.5 to 6 Mbit/s and 640 to 1920 px wide.
- Shape: up to 30 messages a second. Instant photo pairs: 2 to 5 a second.
- On cellular, uploads of video pieces wait for Stop unless the person allows cellular uploads.

The settings "Upload scan photos" and "Faster live detail" go away: the budget decides.

## 3. Sharp photos in the live 3D

A sharp photo is uploaded in a segment with its pose, lens and depth. When the segment completes, the server makes
it a keyframe of the place, so the web app and the live builders use it within a second or two. The keyframe cut
from the live video remains for phones and links that send no photos.

## 4. Better 3D during the scan, and a shorter final build

A quick build (`quick_mesh_lods`) takes its surface from the phone's LiDAR (`tools/pipeline/lidar_surface.py`) and
paints it with the sharp photos. It estimates no depth, so it never uses a GPU.

- **During the scan** (`app/services/live_build.py`, recipe `live-mesh`): one round at 30, 60, 120 and 240 sharp
  photos, never two at once, on the phone's own cameras. Each photo's sidecar carries the poses of up to 12 depth
  frames around it (`between`), because the frame log only travels after Stop. A round's elements carry
  `through:<version>` in `evidenceRefs`: the web keeps every live surface newer than that on screen.
- **After Stop**: a last round of every photo runs beside the final build. A scan that sent too few photos, or whose
  round is still running, gets its quick model from the final build's own `quick` stage first.
- Each model gives way to a better one: round, quick model of the whole scan, final build. Never the reverse.
- `LIVE_MESH_DAILY` is the limit of rounds in 24 hours over all scans. 0, the default, is off. Needs
  `HEX_PHONE_PHOTOS=1`. A round's files are deleted after two days; the model shown is stored with the place.

Measured on one real scan (90 photos, `infra/modal/mesh_bench.py`), 2026-12-27:

|                                      | Cameras | Build | PSNR | Covered | LiDAR error | Cost  |
| ------------------------------------ | ------- | ----- | ---- | ------- | ----------- | ----- |
| Solved cameras                       | 61 s    | 109 s | 15.8 | 88%     | 13.9 mm     | $0.09 |
| The phone's cameras (`--tracked`)    | 2 s     | 163 s | 15.6 | 89%     | 12.7 mm     | $0.09 |
| Final build (photo depth), same scan | 61 s    | 782 s | 16.0 | 81%     | 56.3 mm     |       |

Known flaws of a quick build: thin things break up, cabinet doors get striped holes, corners get slivers.

The final build skips decoding the movie when the photos cover the scan (section 3), and never waits for the quick
model: the recipe's `beside: normalize` starts that one as soon as the photos are ready, on the phone's cameras, next to
the camera solve and the mesh. It runs without a GPU (`cpu8`) and is tried once more on the L4. If it fails, or the final
model is done first, the build goes on without it. The photos are cut on Modal, which takes the scan straight
from storage (`Workdir.link_input`): the worker neither downloads nor decodes it.

Release Modal (`modal.yml`) before the worker, and roll the worker back before Modal: an older Modal does not know how
to read a scan from storage, and an older worker keeps only one of a build's two running calls. Neither while a scan
is being built.

## 5. The live view only gets better

**One surface from all depth.** The live builder fuses every depth picture of a recording phone into one volume
(`tools/live/buildup/fusion.py`, `shape.py`) and sends the blocks that changed on topic `shape.v1`. Each block replaces
the one before it whole, so nothing is left over, noise averages out, and what the phone sees through is carved away.
The same blocks are stored: a place looks the same after a reload. A block changes often while it is new and rarely
once it is good (0.4 s up to 4 s apart). The phone's pictures still colour it.

The rest of this section is the way without it: a server that does not fuse, or a phone whose depth does not arrive.

The phone cuts each ARKit anchor into batches of 300 triangles by index. When ARKit revises the anchor the order
changes, so batch 7 comes back as another piece of the room, seconds before its neighbours fill the hole it left. On
a real 68 s scan 107 of 858 updates took away more than half of what the batch had shown. The rules in
`apps/web/src/scene/layers`:

- Replaced surface leaves triangle by triangle, only where newer surface stands (`occupancy.ts`), or where the phone
  has since seen past it (`seesPast`). What is left goes once the build shows it.
- The instant pictures (80 x 60 depths) fill only what nothing else shows, and are drawn 12 cm behind real surface and reach 8 cm
  under it, so no crack shows.
- The same pictures colour the LiDAR surface until a saved photo of it arrives, so it is not grey first.
- A photo gives way only to one with 1.4 times its detail there, and the change is a half-second cross-fade.
- While a scan arrives the picture does not go back to full resolution in every short pause (`stage.ts`).

`e2e/scene-steady.spec.ts` replays a made-up scan with reshuffled batches and adds up, over the scan, the share of
the room that lost its surface or got clearly worse. Before: 0.22 to 0.25 lost, 0.07 to 0.13 worse. Now: under 0.001
and 0.0003 to 0.013.
