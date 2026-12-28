"""`infra/modal/app.py`'s `S3Transfer`, the container's side of every byte, without `modal`.

The class is read out of `app.py` with `ast` (the file imports `modal` at the top, which
this project deliberately does not install) and driven against an in-memory stand-in for
boto3's client: the five calls it makes, with S3's semantics for them. What is pinned is
the mirror the checkpoint syncer relies on -- and that what a call has just downloaded is
not sent straight back: a block's part used to re-upload the prior it was sent, and the
join every finished block it was sent, within the syncer's first minute.
"""

from __future__ import annotations

import ast
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

APP = Path(__file__).resolve().parents[3] / "infra" / "modal" / "app.py"
WANTED = {"S3Transfer", "_parallel", "_signature", "TRANSFER_WORKERS"}


def s3_transfer() -> Any:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    body: list[ast.stmt] = [
        node
        for node in tree.body
        if (isinstance(node, ast.ClassDef | ast.FunctionDef) and node.name in WANTED)
        or (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id in WANTED for t in node.targets)
        )
    ]
    assert {getattr(n, "name", None) for n in body} >= {"S3Transfer", "_parallel", "_signature"}
    namespace: dict[str, Any] = {"Any": Any, "Path": Path}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(APP), "exec"), namespace)
    return namespace["S3Transfer"]


class Bucket:
    """boto3's S3 client, the calls `S3Transfer` makes, over a dict."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []
        self.deletes: list[str] = []
        self.modified: dict[str, datetime] = {}

    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        self.objects[key] = Path(filename).read_bytes()
        self.uploads.append(key)
        self.modified[key] = datetime(2026, 11, 7, 0, 0, len(self.uploads) % 60, tzinfo=UTC)

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        Path(filename).write_bytes(self.objects[key])

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        if Key not in self.objects:
            raise KeyError(Key)
        return {"ContentLength": len(self.objects[Key]), "LastModified": self.modified[Key]}

    def list_objects_v2(self, Bucket: str, Prefix: str, **_: Any) -> dict[str, Any]:  # noqa: N803
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        return {
            "Contents": [{"Key": k, "LastModified": self.modified.get(k)} for k in keys],
            "IsTruncated": False,
        }

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)
        self.deletes.append(Key)


def checkpoint(root: Path) -> Path:
    (root / "block-prior").mkdir(parents=True)
    (root / "block-prior" / "prior.npz").write_bytes(b"p" * 5000)
    (root / "blocks").mkdir()
    (root / "blocks" / "plan.json").write_text("{}", encoding="utf-8")
    return root


def test_what_a_call_downloaded_is_not_uploaded_again(tmp_path: Path) -> None:
    bucket = Bucket()
    worker = s3_transfer()(bucket, "b")
    worker.put("runs/r/train/parts/b0/checkpoint", checkpoint(tmp_path / "sent"))
    bucket.uploads.clear()

    # The container: a fresh transfer, the checkpoint fetched, then the syncer's puts.
    container = s3_transfer()(bucket, "b")
    local = tmp_path / "sandbox" / "checkpoint"
    fetched = container.get("runs/r/train/parts/b0/checkpoint", local)
    assert fetched == 5002

    assert container.put("runs/r/train/parts/b0/checkpoint", local) == 0
    assert bucket.uploads == [] and bucket.deletes == []

    # What the stage writes goes up, and only that; a file it changes goes up again.
    (local / "blocks" / "block_000.json").write_text('{"index": 0}', encoding="utf-8")
    assert container.put("runs/r/train/parts/b0/checkpoint", local) == len('{"index": 0}')
    assert bucket.uploads == ["runs/r/train/parts/b0/checkpoint/blocks/block_000.json"]
    (local / "blocks" / "plan.json").write_text('{"v": 2}', encoding="utf-8")
    container.put("runs/r/train/parts/b0/checkpoint", local)
    assert bucket.uploads[-1] == "runs/r/train/parts/b0/checkpoint/blocks/plan.json"
    assert bucket.objects["runs/r/train/parts/b0/checkpoint/blocks/plan.json"] == b'{"v": 2}'


def test_a_downloaded_member_the_stage_deletes_is_deleted_from_the_bucket(tmp_path: Path) -> None:
    """The join merges the finished blocks and deletes them from `checkpoint/`; the mirror
    must still delete them remotely, or the next restore brings them back."""
    bucket = Bucket()
    s3_transfer()(bucket, "b").put("k", checkpoint(tmp_path / "sent"))
    container = s3_transfer()(bucket, "b")
    local = tmp_path / "local"
    container.get("k", local)

    shutil.rmtree(local / "block-prior")
    uploaded = len(bucket.uploads)
    container.put("k", local)

    assert sorted(bucket.objects) == ["k/blocks/plan.json"]
    assert bucket.deletes == ["k/block-prior/prior.npz"]
    assert len(bucket.uploads) == uploaded  # nothing re-sent on the way


def test_a_single_object_round_trips(tmp_path: Path) -> None:
    bucket = Bucket()
    transfer = s3_transfer()(bucket, "b")
    source = tmp_path / "one.bin"
    source.write_bytes(b"x" * 10)
    assert transfer.put("k/one", source) == 10
    assert transfer.get("k/one", tmp_path / "back" / "one.bin") == 10
    assert (tmp_path / "back" / "one.bin").read_bytes() == b"x" * 10


def test_input_mtimes_are_stable_across_downloads_for_resume_identity(tmp_path: Path) -> None:
    bucket = Bucket()
    transfer = s3_transfer()(bucket, "b")
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.jpg").write_bytes(b"image")
    transfer.put("frames", source)
    transfer.put("poses.bin", source / "a.jpg")
    for name in ("first", "retry"):
        transfer.get("frames", tmp_path / name / "frames")
        transfer.get("poses.bin", tmp_path / name / "poses.bin")
    for suffix in ("frames/a.jpg", "poses.bin"):
        left, right = (tmp_path / name / suffix for name in ("first", "retry"))
        assert left.stat().st_mtime_ns == right.stat().st_mtime_ns
    assert (tmp_path / "first/frames/a.jpg").stat().st_mtime == bucket.modified[
        "frames/a.jpg"
    ].timestamp()


def test_a_file_that_storage_cannot_answer_for_is_not_missing(tmp_path: Path) -> None:
    class ClientError(Exception):
        """botocore's, which carries the answer it got."""

        def __init__(self, code: str) -> None:
            self.response = {"Error": {"Code": code}}

    class Answers(Bucket):
        code = "404"

        def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
            if Key not in self.objects:
                raise ClientError(self.code)
            return super().head_object(Bucket, Key)

    bucket = Answers()
    bucket.objects["there"], bucket.modified["there"] = b"here", datetime(2026, 11, 7, tzinfo=UTC)
    transfer = s3_transfer()(bucket, "b")
    assert transfer.get_file("there", tmp_path / "live/a.hexseg")
    assert (tmp_path / "live/a.hexseg").read_bytes() == b"here"
    assert not transfer.get_file("gone", tmp_path / "b")
    bucket.code = "503"
    with pytest.raises(ClientError):
        transfer.get_file("gone", tmp_path / "b")
