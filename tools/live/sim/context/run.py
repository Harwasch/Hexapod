"""Sequential by design. Share one paid reservation history across all output folders."""

import fcntl
import io
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from PIL import Image

from draw.atlas import Atlas, AtlasError
from draw.contract import TARGET, ContextPhoto, DrawBundle, Picture

from .plan import Pool, counts, key

LEDGER = Path.home() / ".cache/draw-view/context/ledger.json"


class OrderedAtlas(Atlas):
    def _ordered(self, bundle: DrawBundle) -> list[ContextPhoto]:
        return list(bundle.photos)


class Fake:
    leftover = 0

    def __init__(self, folder: Path):
        self.folder = folder

    def estimate_usd(self, bundle: DrawBundle) -> float:
        return 0.04

    async def draw(self, bundle: DrawBundle) -> Picture:
        bundle.validate()
        # A JPEG of the stale render exercises the metrics without revealing truth.
        out = io.BytesIO()
        Image.open(self.folder / "stale.png").save(out, "JPEG", quality=80)
        return Picture(out.getvalue(), *TARGET, 0, 0, "fake")

    async def retry_cleanup(self) -> None:
        pass


def save(path: Path, data: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.flush()
        os.fsync(file.fileno())
    tmp.replace(path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


async def submit(
    model: OrderedAtlas | Fake, bundle: DrawBundle, ledger: Path, history: list[dict], picture: Path
) -> None:
    if bundle.simulated is not True:
        raise ValueError("Only simulated bundles")
    if len(history) >= 80:
        raise RuntimeError("Submission cap")
    if model.estimate_usd(bundle) != 0.04:
        raise RuntimeError("Expected $0.04 per picture")
    entry: dict = {"picture": picture.stem, "status": "pending", "reserved_cents": 4}
    history.append(entry)
    save(ledger, history)
    start = time.monotonic()
    try:
        try:
            result = await model.draw(bundle)
            entry.update(seconds=result.seconds, usd=result.cost_usd)
            with Image.open(io.BytesIO(result.data)) as im:
                im.save(picture, "PNG")
            entry.update(status="done")
        except AtlasError as exc:
            entry.update(
                status="unbilled" if exc.billing is False else "blocked",
                usd=0 if exc.billing is False else 0.04 if exc.billing else None,
            )
        except Exception:  # noqa: BLE001 - suppress all provider detail and fail closed
            entry.update(status="blocked")
    finally:
        try:
            await model.retry_cleanup()
        except Exception:  # noqa: BLE001 - suppress all provider detail and fail closed
            entry.update(status="blocked")
        entry.setdefault("seconds", time.monotonic() - start)
        entry.update(leftover=model.leftover)
        save(ledger, history)
    print(
        picture.stem,
        entry["status"],
        entry["seconds"],
        entry.get("usd"),
        model.leftover,
        flush=True,
    )
    if entry["status"] != "done" or model.leftover:
        raise RuntimeError("Stopped after failure or unconfirmed cleanup")


async def run(root: Path, rows: list[dict], dry: bool) -> None:
    output = root / "dry" if dry else root
    output.mkdir(exist_ok=True)
    ledger = output / "simulated.json" if dry else LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        history = json.loads(ledger.read_text()) if ledger.exists() else []
        if any(e["status"] not in ("done", "unbilled") or e["leftover"] for e in history):
            raise RuntimeError("Unresolved reservation or cleanup in ledger")
        done = {e["picture"] for e in history if e["status"] == "done"}
        counts(rows, done)
        pool = None
        for row in rows:
            folder = root / "cases" / row["layout"]
            if pool is None or pool.folder != folder:
                pool = Pool(folder)
            bundle, digest = pool.bind(row)
            if digest != row["hash"] or row["photos"] != [p.sensor_id for p in bundle.photos]:
                raise ValueError("Inputs differ from plan")
            picture = output / f"{key(row)}.png"
            if picture.stem in done:
                if not picture.exists():
                    raise RuntimeError("Already drawn, recover original file")
                continue
            model = (
                Fake(folder)
                if dry
                else OrderedAtlas(uuid4(), datetime.now(UTC) + timedelta(seconds=600))
            )
            await submit(model, bundle, ledger, history, picture)
            done.add(picture.stem)
