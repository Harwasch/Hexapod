"""One optical pass per recording. Save only numbers, never decoded images."""

import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import attacks
import evidence

DEV = ("1_xyz", "1_rpy", "1_desk")
CHECK = (
    "1_room",
    "1_floor",
    "1_desk2",
    "2_large_with_loop",
)
BASE = Path.home() / ".cache/drone-scan/out/real/e24edbfc2-b0046a143"


def recorded(name, root):
    import tum

    assert name in DEV + CHECK
    rec = tum.Recording(name, controls=True)
    with (BASE / f"{name}-joint.csv").open() as f:
        rows = list(csv.DictReader(f))
    table = root / f"swaps-{name}.csv"
    if name in CHECK and table.exists():
        with table.open() as f:
            saved = list(csv.DictReader(f))
        assert len(saved) == 20 and all(r["seq"] == name for r in saved)
    elif name in CHECK:
        # Reuse this single decode for all predeclared interventions.
        from swaps import trial

        swaps = trial((root, name), rec)
        with table.open("x") as f:
            writer = csv.DictWriter(f, fieldnames=list(swaps[0]))
            writer.writeheader()
            writer.writerows(swaps)
    t = rec.times[rec.sample]
    assert np.allclose(t, [float(row["t"]) for row in rows], rtol=0, atol=1e-6)
    cover = np.array([float(row["covered"]) >= 0.2 for row in rows])
    p, q, ok = [item[rec.sample] for item in rec.pose]
    return (
        rec.keys[False],
        rec.feed,
        rec.intrinsics(True),
        {
            "t": t,
            "cover": cover,
            "ok": ok,
            "packet": rec.helpers[rec.sample],
            "truth": np.c_[p, q.as_quat()],
            "scene": name,
        },
    )


def channels(keys, k):
    from swaps import rgb

    # Split the scan BEFORE optical flow, including the other endpoint
    # of each triangulation. Preserve timestamps for the same drift proxy.
    def stripped(key, proof):
        key = bytearray(key[: 64 + 640 * 480])
        img = np.frombuffer(key, np.uint8, 640 * 480, 64).reshape(480, 640)
        col = np.arange(640)
        edge = evidence.SCAN_EDGE
        img[:, ((col < edge) | (col >= 640 - edge)) != proof] = 128
        return key

    yield "depth", keys, keys, 0.02
    a, b = [
        rgb([stripped(key, proof) for key in keys], k[1]) for proof in [False, True]
    ]
    yield "rgb", a, b, 0.08


def collect(task):
    from swaps import rgb

    name, root = task
    cv2.setNumThreads(1)
    dest = root / f"{name}.npz"
    if dest.exists():
        raise FileExistsError(dest)
    sim = isinstance(name, int)
    keys, images, k, data = attacks.flight(name) if sim else recorded(name, root)
    for tag, proposal, verify, sigma in channels(keys, k):
        if not sim:
            full = keys if tag == "depth" else rgb(keys, k[1])
            data[tag + "full"] = evidence.proposals(
                root / "proposal", full, images, k, True, sigma
            )
        data[tag + "split"] = p = evidence.proposals(
            root / "proposal", proposal, images, k, sigma=sigma
        )
        select = np.ones(len(images), bool) if sim else np.isfinite(p[:, 0])
        w = np.full((len(images), 12), np.nan)
        if select.any():
            w[select] = evidence.measure(verify, images[select], k, sigma)
        data[tag + "witness"] = w
    with dest.open("xb") as f:
        np.savez(f, **data)
    return name, len(images)


def batch(root, names):
    with ProcessPoolExecutor(4) as pool:
        for result in pool.map(collect, ((name, root) for name in names)):
            print(*result, flush=True)


def development(root):
    import report

    out = root / "all-views"
    if not (out / "dev.csv").exists():
        out.mkdir(exist_ok=True)
        (out / "proposal").symlink_to((root / "proposal").resolve())
        batch(out, [*DEV, *range(78)])
        report.main(out, "dev")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    group = sys.argv[2]
    if group == "dev":
        development(root)
    elif group == "check":
        development(root)
        batch(root, CHECK)
    else:
        assert (root / "all-views/dev.csv").exists()
        if int(group) == 78 and not (root / "check.csv").exists():
            # Resume the unmeasured channel after a completed swap pass.
            # Never run a second optical pass or repeat interventions.
            import report

            assert all((root / f"swaps-{seq}.csv").exists() for seq in CHECK)
            assert not any((root / f"{seq}.npz").exists() for seq in CHECK)
            batch(root, CHECK)
            report.main(root, "check")
        batch(root, range(int(group), int(sys.argv[3])))
