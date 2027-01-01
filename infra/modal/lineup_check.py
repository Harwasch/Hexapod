"""Line two finished scans up again from files alone, by the API's own code. No database.

    cd apps/api && python /path/to/lineup.py NEWER OLDER [spots.npz]

Each folder holds the photo pass's output (photo.json, kf_*.t2kf) and the finished build's
photo-poses.json.gz. Prints where the newer scan would stand in the older one's frame, as a
run per set of suspects: numbers only, no picture and no id. `spots.npz` (a, b: the same
spots in either scan's own frame) scores each answer.
"""

import gzip
import json
import sys
import time
import uuid
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.cwd()))

from app.services import place_graph as graph
from app.services.relocalize import View, agree, apply, solve
from app.worker.photo_poses import _bind
from app.models.scene import PhotoPose

Scan = list[tuple[View, bool]]


def read(folder: Path, cameras: str) -> Scan:
    """Views and whether each camera was solved. `cameras`: finished, phone or pinhole."""
    photo = json.loads((folder / "photo.json").read_text())
    data = json.loads(gzip.decompress((folder / "photo-poses.json.gz").read_bytes()))
    if data["first"]:
        raise SystemExit("these are the quick model's cameras, not the finished one's")
    index = {round(t * 1e6): int(i) for i, t, *_ in data["trajectory"]}
    job = uuid.uuid4()
    rows = {
        r["us"]: PhotoPose(
            job_id=job, capture_id=job, frame_us=r["us"], frame_index=index[r["us"]], first=False,
            status=r["status"], pose=r.get("pose"), lens=r.get("lens"), delta=r.get("delta"),
        )
        for r in data["frames"]
    }  # fmt: skip
    wanted = {round(k["t"] * 1e6): k for k in photo["keyframes"]}
    _bind(rows, data["trajectory"], {us: ("photo", None) for us in wanted})
    have = [(k, rows[us]) for us, k in sorted(wanted.items()) if us in rows and rows[us].pose]
    views = []
    for k, row in have:
        patch = (folder / k["file"]).read_bytes()
        try:
            if cameras == "phone":
                view = View.read(k["pose"], patch)
            else:
                assert row.pose
                view = View.read(row.pose, patch, None if cameras == "pinhole" else row.lens)
        except ValueError:
            continue
        views.append((view, row.status == "solved"))
    return views


def pick(scan: Scan, most: int, shift: float = 0.0) -> list[View]:
    """The line-up's own rule: evenly over the walk. `shift` moves it by a part of a step."""
    views = [v for v, _ in scan]
    if len(views) <= most:
        return views
    at = np.linspace(0, len(views) - 1, most) + shift * (len(views) - 1) / (most - 1)
    return [views[i] for i in sorted(set(np.clip(at.round().astype(int), 0, len(views) - 1)))]


def run(name: str, mine: list[View], refs: list[View], spots: tuple | None) -> None:
    began = time.monotonic()
    centres, idf = graph.vocabulary(mine + refs)
    keys = [graph.describe(v, centres, idf) for v in mine]
    sims = np.array([[float(graph.describe(v, centres, idf) @ k) for v in refs] for k in keys])
    theirs = np.argsort(-sims.max(0))[: graph.SHORTLIST]
    ours = np.argsort(-sims[:, theirs].max(1))[: graph.SHORTLIST]
    fit, how = solve([mine[j] for j in sorted(ours)], [refs[i] for i in sorted(theirs)]), "short"
    if not fit or not fit.automatic:
        fit, how = agree(mine, refs), "pairs"
    if not fit:
        print(f"{name:30s} no fit", flush=True)
        return
    pose = graph.flatten(fit.transform)
    x, y, z = pose[:3, 3]
    text = f"{name:30s} {len(mine)}x{len(refs)} {how} joins={fit.automatic} "
    text += f"heading {np.degrees(graph.yaw(pose)):+.2f} at {x:+.4f} {y:+.4f} {z:+.4f}"
    if spots:
        a, b = spots
        gap = 100 * np.linalg.norm(apply(pose, a) - b, axis=1)
        far = np.linalg.norm(a, axis=1)
        far = far >= np.quantile(far, 0.8)
        text += f" gap cm {np.median(gap):.2f} far {np.median(gap[far]):.2f}"
    s = fit.stats
    text += f" rms {100 * s['rmsM']:.2f} tilt {s['tiltDeg']:.2f} pairs {s.get('pairs', 0)}"
    print(f"{text} {time.monotonic() - began:.0f}s", flush=True)


def main(newer: str, older: str, saved: str | None = None) -> None:
    spots = None
    if saved:
        with np.load(saved) as z:
            keys = ["a", "b"] if "a" in z.files else z.files[:2]
            spots = tuple(np.asarray(z[k], float) for k in keys)
    a, b = read(Path(newer), "finished"), read(Path(older), "finished")
    print(f"photos {len(a)} and {len(b)}, solved {sum(s for _, s in a)} and {sum(s for _, s in b)}")
    most = graph.MAX_VIEWS_PER_SCAN
    for shift in (0.0, 0.33, -0.33):
        run(f"as it would run, shift {shift}", pick(a, most, shift), pick(b, most, shift), spots)
    a2, b2 = ([row for row in scan if row[1]] for scan in (a, b))
    if min(len(a2), len(b2)) >= 8:
        run("solved cameras only", pick(a2, most), pick(b2, most), spots)
    for kind in ("pinhole", "phone"):
        a3, b3 = read(Path(newer), kind), read(Path(older), kind)
        run(f"{kind} instead", pick(a3, most), pick(b3, most), spots)


if __name__ == "__main__":
    main(*sys.argv[1:])
