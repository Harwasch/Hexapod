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

Whether the movie keeps its media bytes in place at finish is an assumption until a simulator test has measured
the share of pieces that stay the same. If it is low, the recorder writes 2-second movies instead.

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

While photos arrive, the cloud solves their positions and makes a quick build: the surface comes from the phone's
LiDAR (`tools/pipeline/lidar_surface.py`), painted with the sharp photos. It needs no GPU. Each quick build
replaces the last one in the place. The final build starts from the frames and positions already worked out.

Only the quick build's stage exists (`surface: lidar`). Running it during a scan stays unbuilt until its cost and
look have been measured on real scans (`infra/modal/mesh_bench.py`, variant `quick`).
