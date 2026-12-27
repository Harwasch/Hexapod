"""The quality bar, from the API's side: the phone's preview options, Refine, and the
verdict a finished run leaves on its capture."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Capture, Job, JobStep, Site
from app.models.enums import CaptureKind, RunStatus
from app.storage import S3Storage
from app.worker import registration
from app.worker.params import without_stale_roi
from app.worker.pipeline_bridge import load_recipe, plan_recipe
from tests.test_phone import PHONE, WRITE, client, uploaded

__all__ = ["client"]  # the fixture, re-used from the phone key's own tests

import_module("stages")  # registers the shipped implementations

#: photo-reconstruct v15, in order: `train` is ordinal 5 (georeference and align moved
#: before training in M3b, so a Refine from `train` keeps them with the poses; M4 put
#: `confidence` between `place` and `package`, and M5 `surface` after it).
STAGES = (
    "normalize",
    "pose",
    "georeference",
    "align",
    "mask",
    "train",
    "compensate",
    "quality",
    "place",
    "confidence",
    "surface",
    "package",
    "thumbnail",
    "ground_samples",
    "manifest",
    "register",
)

PREVIEW: dict[str, Any] = {
    "normalize": {"max_side": 1600, "fps": 4},
    "train": {"schedule_scale": 0.1, "cap_max": 200_000, "train_max_side": 800},
    "quality": {"mode": "preview", "bar": "balanced"},
}

SUMMARY: dict[str, Any] = {
    "mode": "preview",
    "bar": "balanced",
    "barApplied": "balanced",
    "roi": {"center": [0.1, -0.2, 3.5], "radius": 0.8, "frame": "colmap"},
    "gaussians": {
        "in": 200_000,
        "out": 180_000,
        "keep": 120_000,
        "context": 60_000,
        "drop": 20_000,
    },
    "keepPct": 62.0,
    "keepVerifiedPct": 48.5,
    "contextPct": 90.5,
    "heldOutPsnr": 23.04,
    "views": {"medianRoi": 31},
    "gsd": {"metric": False, "medianRoiMm": None},
    "tips": [{"id": "from-above", "text": "Add frames from above."}],
}


def _process(client: TestClient, db: Session, params: dict[str, Any] | None = None) -> str:
    mine = client.post("/api/v1/phone/captures", json={}, headers=PHONE).json()["capture"]
    uploaded(db, mine["id"])
    started = client.post(
        f"/api/v1/phone/captures/{mine['id']}/process",
        json={"recipe": "photo-reconstruct", "params": PREVIEW if params is None else params},
        headers=PHONE,
    )
    assert started.status_code == 202, started.text
    return str(mine["id"])


def _finish(db: Session, capture_id: str, *, quality: dict[str, Any] | None = SUMMARY) -> Job:
    """The run finished every stage, and its registration recorded the verdict."""
    capture = db.get(Capture, uuid.UUID(capture_id))
    assert capture is not None
    job = capture.jobs[-1]
    job.status = RunStatus.COMPLETE
    job.finished_at = datetime.now(tz=UTC)
    for ordinal, stage in enumerate(STAGES):
        step = JobStep(job_id=job.id, stage_id=stage, ordinal=ordinal, impl=stage, attempt=1)
        step.status = RunStatus.COMPLETE
        db.add(step)
    verdict = registration.capture_quality(quality, job.id, "https://cdn.example.com/c.ply")
    capture.quality = None if verdict is None else verdict.model_dump(mode="json", by_alias=True)
    db.commit()
    return job


# --- the phone's options ---------------------------------------------------------------


def test_the_preview_and_refine_options_are_whitelisted_and_checked(
    client: TestClient, db: Session
) -> None:
    capture_id = _process(client, db)
    job = db.get(Capture, uuid.UUID(capture_id)).jobs[-1]  # type: ignore[union-attr]
    assert job.params == PREVIEW
    client.post(f"/api/v1/phone/captures/{capture_id}/stop", headers=PHONE)
    url = f"/api/v1/phone/captures/{capture_id}/process"

    def start(params: dict[str, Any]) -> int:
        body = {"recipe": "photo-reconstruct", "params": params}
        return client.post(url, json=body, headers=PHONE).status_code

    for refused in (
        {"train": {"schedule_scale": 0.01}},
        {"train": {"train_max_side": 5000}},
        {"train": {"opacity_reg": 0.5}},
        {"train": {"antialiased": "yes"}},
        {"train": {"depth_loss": 1}},
        {"train": {"roi": [0, 0, 0]}},
        {"train": {"roi": {"center": [0, 0], "radius": 1}}},
        {"train": {"roi": {"center": [0, 0, "x"], "radius": 1}}},
        {"train": {"roi": {"center": [0, 0, 0], "radius": 0}}},
        {"train": {"roi": {"center": [0, 0, 0], "radius": 1, "frame": "enu"}}},
        {"quality": {"bar": "lenient"}},
        {"quality": {"mode": "draft"}},
        {"quality": {"keep_min_views": 1}},
    ):
        assert start(refused) == 409, refused

    chosen = {
        "train": {
            "antialiased": True,
            "depth_loss": False,
            "opacity_reg": 0.01,
            "roi": {"center": [1, 2.5, -3], "radius": 0.75},
        },
        "quality": {"bar": "strict", "mode": "refine"},
    }
    assert start(chosen) == 202


# --- Refine ----------------------------------------------------------------------------


def test_refine_resumes_the_preview_at_train_inside_its_region(
    client: TestClient, db: Session
) -> None:
    capture_id = _process(client, db)
    job = _finish(db, capture_id)

    refined = client.post(
        f"/api/v1/phone/captures/{capture_id}/refine",
        json={
            "params": {
                "normalize": PREVIEW["normalize"],
                "train": {"cap_max": 1_000_000},
                "quality": {"bar": "strict", "mode": "preview"},
            }
        },
        headers=PHONE,
    )

    assert refined.status_code == 202, refined.text
    body = refined.json()
    assert body["id"] == str(job.id)  # the same run: its frames and poses are kept
    assert body["status"] == "not-started"
    assert body["params"] == {
        # Extraction is unchanged, so these frames and poses can be reused.
        "normalize": PREVIEW["normalize"],
        # The preview's short-schedule knobs are gone; the region is the preview's, and
        # training starts from the preview's own splat.
        "train": {
            "cap_max": 1_000_000,
            "roi": {"center": [0.1, -0.2, 3.5], "radius": 0.8},
            "init_from": "preview",
        },
        "quality": {"bar": "strict", "mode": "refine"},
    }
    states = {step["stageId"]: step["status"] for step in body["steps"]}
    kept = ("normalize", "pose", "georeference", "align", "mask")
    assert STAGES[: STAGES.index("train")] == kept
    assert [states[s] for s in kept] == ["complete"] * len(kept)
    assert {states[s] for s in STAGES[len(kept) :]} == {"not-started"}
    # A second press follows the same queued job.
    again = client.post(f"/api/v1/phone/captures/{capture_id}/refine", json={}, headers=PHONE)
    assert again.status_code == 202
    assert again.json()["id"] == body["id"]
    # Stopped, it still has the preview it started from, and can be refined again.
    stopped = client.post(f"/api/v1/phone/captures/{capture_id}/stop", headers=PHONE)
    assert stopped.json()["status"] == "cancelled"
    retried = client.post(f"/api/v1/phone/captures/{capture_id}/refine", json={}, headers=PHONE)
    assert retried.status_code == 202, retried.text
    assert retried.json()["params"]["train"]["roi"] == {"center": [0.1, -0.2, 3.5], "radius": 0.8}


def test_refine_defaults_to_the_strict_bar(client: TestClient, db: Session) -> None:
    capture_id = _process(client, db)
    _finish(db, capture_id)

    refined = client.post(f"/api/v1/phone/captures/{capture_id}/refine", json={}, headers=PHONE)

    assert refined.status_code == 202, refined.text
    assert refined.json()["params"]["quality"] == {"bar": "strict", "mode": "refine"}


def test_refine_is_refused_where_there_is_nothing_to_refine(
    client: TestClient, db: Session
) -> None:
    capture_id = _process(client, db)
    url = f"/api/v1/phone/captures/{capture_id}/refine"
    # Still running: follow the existing run without duplicating it.
    assert client.post(url, json={}, headers=PHONE).status_code == 202
    # Finished, but with no quality verdict (a run from before the quality stage).
    _finish(db, capture_id, quality=None)
    assert client.post(url, json={}, headers=PHONE).status_code == 409
    # Nobody else's capture, and not without the key.
    assert client.post(url, json={}).status_code == 401
    other = client.post(
        "/api/v1/captures",
        json={"name": "desktop", "kind": "video"},
        headers={"Authorization": f"Bearer {WRITE}"},
    ).json()
    refused = client.post(f"/api/v1/phone/captures/{other['id']}/refine", json={}, headers=PHONE)
    assert refused.status_code == 401
    # A capture never processed.
    fresh = client.post("/api/v1/phone/captures", json={}, headers=PHONE).json()["capture"]
    idle = client.post(f"/api/v1/phone/captures/{fresh['id']}/refine", json={}, headers=PHONE)
    assert idle.status_code == 409


def test_a_capture_reads_back_its_verdict(client: TestClient, db: Session) -> None:
    capture_id = _process(client, db)
    job = _finish(db, capture_id)

    owner = {"Authorization": f"Bearer {WRITE}"}
    quality = client.get(f"/api/v1/captures/{capture_id}", headers=owner).json()["quality"]

    assert quality == {
        "jobId": str(job.id),
        "mode": "preview",
        "bar": "balanced",
        "barApplied": "balanced",
        "keepPct": 62.0,
        "keepVerifiedPct": 48.5,
        "contextPct": 90.5,
        "heldOutPsnr": 23.04,
        "gaussians": {
            "total": 200_000,
            "kept": 180_000,
            "keep": 120_000,
            "context": 60_000,
            "drop": 20_000,
        },
        "roi": {"center": [0.1, -0.2, 3.5], "radius": 0.8},
        "tips": [{"id": "from-above", "text": "Add frames from above."}],
        "gsdMm": None,
        "medianViews": 31,
        "coverageUrl": "https://cdn.example.com/c.ply",
    }


# --- what a finished run leaves behind -------------------------------------------------


def test_a_summary_that_does_not_parse_costs_the_forecast_not_the_run() -> None:
    job_id = uuid.uuid4()
    assert registration.capture_quality(None, job_id, None) is None
    broken = {**SUMMARY, "roi": {"center": [1, 2], "radius": -1}}
    assert registration.capture_quality(broken, job_id, None) is None
    odd = registration.capture_quality({"mode": "draft", "bar": "lenient"}, job_id, None)
    assert odd is not None
    assert (odd.mode, odd.bar, odd.roi, odd.tips) == ("refine", "everything", None, [])


def test_registration_publishes_the_coverage_and_records_the_verdict(
    db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    capture = Capture(slug="spool-table", name="Spool table", kind=CaptureKind.VIDEO, metadata_={})
    db.add(capture)
    db.flush()
    job = Job(capture_id=capture.id, recipe="photo-reconstruct", recipe_version="8", params={})
    db.add(job)
    db.commit()
    storage.put_object(f"runs/{job.id}/package/splat/tileset.json", b"{}", "application/json")
    storage.put_object(
        f"runs/{job.id}/place/coverage_enu.ply", b"ply\n", "application/octet-stream"
    )

    def register(document: dict[str, Any], job_id: uuid.UUID) -> None:
        path = tmp_path / f"{job_id}.json"
        path.write_text(json.dumps(document))
        registration.register(
            db,
            storage,
            capture=capture,
            job_id=job_id,
            registration=registration.Registration.read(path),
            tiles_stage_id="package",
            coverage_stage_id="place",
        )

    georef = {"lat": 51.5, "lon": -0.12, "height": 10.0, "georefMethod": "manual"}
    register({"georef": georef, "quality": SUMMARY, "coverage": "coverage_enu.ply"}, job.id)

    db.refresh(capture)
    assert capture.quality is not None
    assert capture.quality["mode"] == "preview"
    assert capture.quality["roi"] == {"center": [0.1, -0.2, 3.5], "radius": 0.8}
    url = f"https://cdn.example.com/twin-worker-test/runs/{job.id}/place/coverage_enu.ply"
    assert capture.quality["coverageUrl"] == url
    site = db.get(Site, capture.site_id)
    assert site is not None and site.metadata_["coverageUrl"] == url
    # The legend's "verified by held-out frames" share travels with the overlay.
    assert site.metadata_["keepVerifiedPct"] == 48.5

    # A later run with no quality stage clears both: a verdict and an overlay describe
    # the run that measured them, and that is no longer the one on the globe.
    register({"georef": georef}, job.id)
    db.refresh(capture)
    db.refresh(site)
    assert capture.quality is None
    assert "coverageUrl" not in site.metadata_
    assert "keepVerifiedPct" not in site.metadata_


# --- the worker's guard ----------------------------------------------------------------


def test_a_region_is_only_passed_on_over_the_poses_it_was_measured_in() -> None:
    plan = plan_recipe(load_recipe("photo-reconstruct"))
    resolved: dict[str, dict[str, Any]] = {
        "train": {"cap_max": 500_000, "roi": {"center": [0, 0, 0], "radius": 1}},
        "quality": {"mode": "refine"},
    }

    kept, dropped = without_stale_roi(resolved, plan, {"normalize", "pose", "mask"})
    assert kept == resolved and dropped == []

    fresh, dropped = without_stale_roi(resolved, plan, set())
    assert dropped == ["train"]
    assert fresh == {"train": {"cap_max": 500_000}, "quality": {"mode": "refine"}}
    assert resolved["train"]["roi"]  # the caller's copy is untouched

    # A support mask is a region in the same frame, and goes the same way.
    masked = {"train": {"support_mask": {"kind": "voxels"}, "cap_max": 1}}
    fresh, dropped = without_stale_roi(masked, plan, set())
    assert dropped == ["train"] and fresh == {"train": {"cap_max": 1}}


def test_refine_trains_inside_the_previews_support_mask_when_it_has_one(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    """The region is the voxels the preview's well-supported splats occupy -- any shape --
    read from its quality.json; the sphere is only the fallback."""
    from app.storage import get_storage

    capture_id = _process(client, db)
    job = _finish(db, capture_id)
    mask = {
        "kind": "voxels",
        "frame": "colmap",
        "origin": [0, 0, 0],
        "voxel": 0.1,
        "dims": [2, 2, 2],
        "voxels": 3,
        "bits": "eJxrAAAAggCB",
    }
    storage.put_object(
        f"runs/{job.id}/quality/quality.json",
        json.dumps({"supportMask": mask}).encode(),
        "application/json",
    )
    client.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    try:
        refined = client.post(f"/api/v1/phone/captures/{capture_id}/refine", json={}, headers=PHONE)
    finally:
        client.app.dependency_overrides.pop(get_storage)  # type: ignore[attr-defined]

    assert refined.status_code == 202, refined.text
    train = refined.json()["params"]["train"]
    assert train["support_mask"] == mask
    assert "roi" not in train
    assert train["init_from"] == "preview"


def test_a_refine_may_ask_to_train_from_scratch(client: TestClient, db: Session) -> None:
    """`init_from: sfm` is the phone's way out of starting from the preview's splat."""
    capture_id = _process(client, db)
    _finish(db, capture_id)

    refined = client.post(
        f"/api/v1/phone/captures/{capture_id}/refine",
        json={"params": {"train": {"init_from": "sfm", "init_schedule_scale": 0.6}}},
        headers=PHONE,
    )

    assert refined.status_code == 202, refined.text
    train = refined.json()["params"]["train"]
    assert train["init_from"] == "sfm"
    assert train["init_schedule_scale"] == 0.6
    # Stopped, so that the next Refine is not refused for running already.
    stopped = client.post(f"/api/v1/phone/captures/{capture_id}/stop", headers=PHONE)
    assert stopped.status_code == 200
    bad = client.post(
        f"/api/v1/phone/captures/{capture_id}/refine",
        json={"params": {"train": {"init_from": "random"}}},
        headers=PHONE,
    )
    assert bad.status_code == 409


def test_refine_with_full_data_settings_restarts_poses_without_preview_coordinates(
    client: TestClient, db: Session
) -> None:
    capture_id = _process(client, db)
    _finish(db, capture_id)
    refined = client.post(
        f"/api/v1/phone/captures/{capture_id}/refine",
        json={"params": {"normalize": {}, "train": {"init_from": "preview"}}},
        headers=PHONE,
    )
    assert refined.status_code == 202, refined.text
    body = refined.json()
    assert body["params"]["normalize"] == {}
    assert body["params"]["train"] == {"init_from": "sfm"}
    assert {step["status"] for step in body["steps"]} == {"not-started"}

    # A stopped Refine still carries the old Preview verdict. Repeating Refine must
    # not attach its region to the newly requested coordinate frame.
    client.post(f"/api/v1/phone/captures/{capture_id}/stop", headers=PHONE)
    again = client.post(f"/api/v1/phone/captures/{capture_id}/refine", json={}, headers=PHONE)
    assert again.status_code == 202, again.text
    assert again.json()["params"]["train"] == {"init_from": "sfm"}
