"""Building a place's physics scene: one queued place at a time, in a process of its own.

`tools/sim` runs as a child with no credentials in its environment: it reads one file of
geometry and writes one file of solids. It also keeps MuJoCo and CoACD, and the memory a large
room takes, out of the worker.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import REPO_ROOT
from app.models.base import utcnow
from app.models.scene import Scene
from app.models.sim_scene import SimScene
from app.services import model_geometry, place_lod, sim_scenes

log = logging.getLogger("app.worker")

SIM_DIR = Path(os.environ.get("SIM_DIR") or REPO_ROOT / "tools" / "sim").resolve()
#: Shorter than `sim_scenes.LEASE`, so a slow build ends before another worker takes it.
TIMEOUT_S = 480.0
MAX_ATTEMPTS = 3
#: Scan surface this close to a modelled object is that object, seen by the scanner.
NEAR_M = 0.03

Convert = Callable[[Path, Path, threading.Event | None], None]


class ConversionError(RuntimeError):
    """The converter ended without a scene."""


class StoppedError(RuntimeError):
    """The worker is stopping; the place goes back in the queue."""


def run_converter(source: Path, out: Path, stop: threading.Event | None = None) -> None:
    env = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR") if k in os.environ}
    env |= {"PYTHONPATH": str(SIM_DIR), "PYTHONDONTWRITEBYTECODE": "1"}
    log_path = out.with_suffix(".log")
    with log_path.open("wb") as output:
        child = subprocess.Popen(  # noqa: S603 - our own module, on files we wrote
            [sys.executable, "-m", "worldops_sim.place", str(source), str(out)],
            cwd=out.parent,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + TIMEOUT_S
        try:
            while child.poll() is None:
                if stop is not None and stop.is_set():
                    raise StoppedError
                if time.monotonic() > deadline:
                    raise ConversionError(f"took longer than {TIMEOUT_S:.0f} s")
                time.sleep(0.1)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    if child.returncode != 0 or not out.is_file():
        lines = log_path.read_text(errors="replace").strip().splitlines()
        raise ConversionError(lines[-1] if lines else f"exit {child.returncode}")


def _without_objects(
    xyz: NDArray[np.float64], faces: NDArray[np.int64], boxes: list[NDArray[np.float64]]
) -> NDArray[np.int64]:
    """Scan faces that are not one of the modelled objects, or it would stand inside itself."""
    centers = xyz[faces].mean(axis=1)
    keep = np.ones(len(faces), dtype=bool)
    for corners in boxes:
        # Corner order is (-,-,-), (-,-,+), (-,+,-), ..., so three edges leave corner 0.
        edges = corners[[4, 2, 1]] - corners[0]
        size = np.linalg.norm(edges, axis=1)
        along = (centers - corners[0]) @ (edges / size[:, None]).T
        keep &= ~np.all((along > -NEAR_M) & (along < size + NEAR_M), axis=1)
    kept: NDArray[np.int64] = faces[keep]
    return kept


def write_source(
    db: Session, scene_id: UUID, wanted: sim_scenes.Source, row: SimScene, path: Path
) -> None:
    """The place as `worldops_sim.place` reads it. Objects unchanged since the last scene go
    along as the solids they already have."""
    version = sim_scenes.latest_model(db, scene_id)
    models = sim_scenes.model_objects(db, scene_id, version) if version is not None else []
    done: dict[str, dict[str, Any]] = {}
    if row.manifest is not None:
        stored = json.loads(gzip.decompress(row.manifest))["objects"]
        done = {o["id"]: o for o in stored}
    listed: list[dict[str, Any]] = []
    boxes: list[NDArray[np.float64]] = []
    arrays: dict[str, NDArray[Any]] = {}
    for obj in models:
        it = sim_scenes.item(obj)
        corners = np.array([model_geometry.box_corners(part) for part in obj.parts])
        boxes += list(corners)
        entry: dict[str, Any] = {
            "id": it.id,
            "movable": it.movable,
            "shell": it.shell,
            "class": obj.class_name or obj.name,
            "material": None if obj.material == "other" else obj.material,
        }
        k = len(listed)
        if it.id in done and row.objects.get(it.id) == it.key:
            entry["built"] = done[it.id] | {"movable": it.movable}
        else:
            # Parts alone are exact boxes. As a mesh they would only be guessed back.
            mesh = model_geometry.built(obj) if obj.mesh_base64 else None
            arrays[f"o{k}_v"] = mesh.vertices if mesh else np.zeros((0, 3))
            arrays[f"o{k}_f"] = (
                mesh.faces.astype(np.int64) if mesh else np.zeros((0, 3), dtype=np.int64)
            )
            arrays[f"o{k}_b"] = corners
        listed.append(entry)
    vertices, faces = np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    if wanted.building != sim_scenes.MODELLED:
        chunks = place_lod.chunks(db, scene_id, place_lod.mesh_elements(db, scene_id, utcnow()))
        start = 0
        points, triangles = [vertices], [faces]
        for _, _, xyz, tris in chunks:
            points.append(xyz)
            triangles.append(tris + start)
            start += len(xyz)
        vertices, faces = np.concatenate(points), np.concatenate(triangles)
        faces = _without_objects(vertices, faces, boxes)
    named: dict[str, Any] = {"shell_v": vertices, "shell_f": faces, **arrays}
    np.savez(path, objects=np.array(json.dumps(listed)), **named)


def _claim(db: Session) -> SimScene | None:
    row = db.scalar(
        select(SimScene)
        .where(SimScene.scene_id.in_(sim_scenes.waiting()))
        .order_by(SimScene.requested_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if row is None:
        db.commit()
        return None
    row.claimed_at = utcnow()
    row.attempts += 1
    db.commit()
    return row


def _finish(db: Session, row: SimScene, claimed: Any, **values: Any) -> bool:
    """Write the outcome if the claim is still ours."""
    done = db.execute(
        update(SimScene)
        .where(SimScene.scene_id == row.scene_id, SimScene.claimed_at == claimed)
        .values(claimed_at=None, **values)
        .returning(SimScene.scene_id)
    ).first()
    db.commit()
    return done is not None


def convert_one(
    sessions: sessionmaker[Session],
    *,
    stop: threading.Event | None = None,
    convert: Convert = run_converter,
) -> bool:
    """Build the physics scene of the place that has waited longest. False: none is waiting."""
    with sessions() as db:
        row = _claim(db)
        if row is None:
            return False
        scene_id, claimed, attempts = row.scene_id, row.claimed_at, row.attempts
        started = time.monotonic()
        head = db.get(Scene, scene_id)
        wanted = sim_scenes.source(db, scene_id)
        if head is None or head.deleted_at is not None or wanted is None:
            _finish(db, row, claimed, requested_at=None)
            return True
        fingerprint = wanted.fingerprint
        try:
            with tempfile.TemporaryDirectory(prefix="sim-") as scratch:
                source, out = Path(scratch) / "place.npz", Path(scratch) / "scene.json"
                write_source(db, scene_id, wanted, row, source)
                db.rollback()  # no transaction stays open while the converter runs
                convert(source, out, stop)
                manifest = json.loads(out.read_bytes())
        except StoppedError:
            _finish(db, row, claimed, attempts=attempts - 1)
            return True
        except Exception as error:
            db.rollback()
            log.exception("worker: the physics scene of %s failed", scene_id)
            values: dict[str, Any] = {"error": f"{type(error).__name__}: {error}"[:500]}
            if attempts >= MAX_ATTEMPTS:
                values |= {"failed": fingerprint, "requested_at": None}
            _finish(db, row, claimed, **values)
            return True
        report = manifest.pop("report", None)
        kept = _finish(
            db,
            row,
            claimed,
            requested_at=None,
            attempts=0,
            failed=None,
            error=None,
            building=wanted.building,
            objects={o.id: o.key for o in wanted.objects.values()},
            manifest=gzip.compress(json.dumps(manifest, separators=(",", ":")).encode()),
            report=report,
            built_at=utcnow(),
        )
        log.info(
            "worker: physics scene of %s %s in %.1f s",
            scene_id,
            "built" if kept else "dropped, another worker has it,",
            time.monotonic() - started,
        )
        return True
