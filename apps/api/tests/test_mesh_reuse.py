import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

from app.models import Capture, CaptureFile
from app.models.enums import UploadStatus
from app.models.scene import SceneScan
from app.services import mesh_reuse, place_retention
from app.storage import S3Storage
from app.worker.pipeline_bridge import load_recipe


def test_sources_follow_replaced_objects_and_segments() -> None:
    db, storage = Mock(), Mock()
    capture = Capture(id=uuid4(), slug="test")
    capture.files = [CaptureFile(storage_key="archive", status=UploadStatus.COMPLETE)]
    storage.head_object.return_value.etag = "v1"
    storage.head_object.return_value.size = 12
    recipe = load_recipe("photo-mesh")
    first = mesh_reuse.source(db, storage, capture, recipe)
    storage.head_object.return_value.etag = "v2"
    assert first != mesh_reuse.source(db, storage, capture, recipe)
    assert first != mesh_reuse.source(
        db, storage, capture, recipe.with_params({"pose": {"colmap": "5"}})
    )


def test_complete_only_and_delete(storage: S3Storage) -> None:
    now = int(time.time())
    capture = uuid4()
    source = f"{capture.hex}-" + "a" * 64
    scan = SceneScan(stopped_at=datetime.now(UTC), capture_id=capture)
    receipt = {"created": now, "source": source, "frames": 120}
    for group in ("core", "surface"):
        key = f"mesh-cache/{source}/{now}/{group}/" + ("b" * 64)
        receipt[group] = key
        storage.put_object(key + "/index.json", json.dumps({"a": 1}).encode(), "application/json")
        storage.put_object(key + "/files/a", b"A", "application/octet-stream")
    scan.mesh_cache = receipt
    assert mesh_reuse.lookup(storage, scan, source, 30, "texture") == receipt
    assert not mesh_reuse.lookup(storage, scan, source, 0, "texture")
    storage.delete_object(key + "/files/a")
    assert not mesh_reuse.lookup(storage, scan, source, 30, "texture")
    place_retention.delete_scan(Mock(), scan)
    assert scan.mesh_cache is None
    mesh_reuse.sweep(storage, 30, now + 31 * 86400)
    assert not storage.list_objects("mesh-cache/").objects


def test_options_quote_available_generation_and_miss(monkeypatch: Any) -> None:
    from datetime import timedelta

    from app.services import scan_improve

    now = datetime.now(UTC)
    scan = SceneScan(
        started_at=now - timedelta(minutes=4),
        stopped_at=now,
        capture_id=uuid4(),
        mesh_cache={"frames": 350},
    )
    source = Mock(return_value="source")
    monkeypatch.setattr(mesh_reuse, "source", source)
    monkeypatch.setattr(mesh_reuse, "lookup", Mock(return_value=scan.mesh_cache))
    kwargs = dict(db=Mock(), settings=Mock(), storage=Mock())
    hit = scan_improve.options(scan, **kwargs)
    source.assert_called_once()
    scan.mesh_cache = None
    miss = scan_improve.options(scan, **kwargs)
    assert hit.options[1].minutes == 18 < miss.options[1].minutes


def test_worker_only_uses_its_own_receipt(tmp_path: Path, monkeypatch: Any) -> None:
    import pytest

    from app.models import Job
    from app.worker import params
    from app.worker.config import WorkerConfig
    from app.worker.pipeline_bridge import plan_recipe
    from app.worker.runner import JobSupervisor

    db = Mock()
    job = Job(id=uuid4(), capture_id=uuid4(), recipe="photo-mesh", params={})
    scan = SceneScan(
        id=uuid4(), capture_id=job.capture_id, improve_job_id=job.id, improve_option="detail"
    )
    db.scalar.return_value = scan
    plan = plan_recipe(load_recipe("photo-mesh"))
    worker = JobSupervisor(
        Mock(),
        Mock(),
        WorkerConfig(
            workdir_root=tmp_path,
            runner="cloud",
            cloud_providers=("modal",),
            mesh_cache_ttl_days=30,
        ),
    )
    source = Mock(return_value="source")
    monkeypatch.setattr(mesh_reuse, "source", source)
    monkeypatch.setattr(mesh_reuse, "lookup", Mock(return_value={"source": "source"}))
    resolved: dict[str, dict[str, Any]] = {}
    worker._mesh_plan(db, job, plan, resolved)
    assert resolved["mesh"]["_reuse"] == {"source": "source"}
    # Without MESH_CACHE_TTL_DAYS reuse is off: the same receipt is not even looked up.
    worker._config = WorkerConfig(workdir_root=tmp_path, runner="cloud", cloud_providers=("modal",))
    off: dict[str, dict[str, Any]] = {}
    worker._mesh_plan(db, job, plan, off)
    assert "_reuse" not in off.get("mesh", {})
    for key in ("_reuse", "_reference", "_mesh_source"):
        job.params = {"mesh": {key: "forged"}}
        with pytest.raises(ValueError, match="reserved"):
            params.stage_params(plan, Capture(), job)


def test_expiry_before_dispatch_rechecks_cap_and_cannot_restart_a_hit(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import pytest

    from app.models import Job
    from app.worker.config import WorkerConfig
    from app.worker.pipeline_bridge import plan_recipe
    from app.worker.runner import JobSupervisor

    db = Mock()
    job = Job(id=uuid4(), capture_id=uuid4(), recipe="photo-mesh")
    scan = SceneScan(capture_id=job.capture_id, improve_job_id=job.id, improve_option="texture")
    db.scalar.side_effect = [scan, None, scan, uuid4()]
    plan = plan_recipe(load_recipe("photo-mesh"))
    worker = JobSupervisor(
        Mock(),
        Mock(),
        WorkerConfig(
            workdir_root=tmp_path,
            runner="cloud",
            cloud_providers=("modal",),
            cost_cap_usd=0.01,
            mesh_cache_ttl_days=30,
        ),
    )
    monkeypatch.setattr(mesh_reuse, "source", Mock(return_value=None))
    with pytest.raises(ValueError, match="cost cap"):
        worker._mesh_plan(db, job, plan, {})
    with pytest.raises(ValueError, match="resuming"):
        worker._mesh_plan(db, job, plan, {})
