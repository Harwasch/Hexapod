"""Object-storage abstraction.

Large assets are never proxied through the API. Small derived objects (site
thumbnails today) are written directly; big uploads go browser -> storage over
presigned S3 multipart URLs, and the API only ever hands out the URLs.

This layer is deliberately generic: keys are opaque strings, and nothing here
knows about captures, jobs or any key-naming convention.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

#: Default lifetime for a presigned URL. An hour is long enough for one part of
#: a slow mobile upload and short enough that a leaked URL expires on its own.
DEFAULT_EXPIRES_IN = 3600

#: S3 refuses a non-final multipart part smaller than this.
MIN_MULTIPART_PART_SIZE = 5 * 1024 * 1024


class RangeNotHonouredError(RuntimeError):
    """A ranged GET was answered with something other than the range asked for: the
    whole object (a server that ignores `Range`), or another span of it."""


@dataclass(frozen=True)
class StoredObject:
    """One object that exists in the bucket.

    ``etag`` is normalised without S3's surrounding double quotes. For an object
    written by a multipart upload it carries S3's ``-N`` part-count suffix, which
    is why it is not a plain MD5 and must not be treated as one.
    """

    key: str
    url: str
    content_type: str
    size: int
    etag: str | None = None


@dataclass(frozen=True)
class ObjectSummary:
    """A listing entry. Listings carry no content type; S3 does not return one."""

    key: str
    size: int
    etag: str
    last_modified: datetime


@dataclass(frozen=True)
class ObjectPage:
    """One page of a listing.

    ``next_continuation_token`` is None on the last page. Callers walking a whole
    bucket loop while it is not None; nothing here fetches every page for you,
    because a bucket is unbounded.
    """

    objects: tuple[ObjectSummary, ...]
    next_continuation_token: str | None = None

    @property
    def is_truncated(self) -> bool:
        return self.next_continuation_token is not None


@dataclass(frozen=True)
class MultipartPart:
    """One finished part, as reported by the uploader.

    ``etag`` may be given with or without S3's surrounding quotes; the backend
    normalises it. A browser reads this off the PUT response's ``ETag`` header,
    which requires ``ExposeHeaders: ["ETag"]`` in the bucket's CORS rule --
    without it the header is invisible to JavaScript and a multipart upload can
    never be completed. See infra/cors/upload.json.
    """

    part_number: int
    etag: str


class ObjectBody(Protocol):
    def read(self, size: int, /) -> bytes: ...
    def close(self) -> None: ...


class ObjectStorage(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    @property
    def bucket(self) -> str:
        """The bucket these keys live in.

        Exposed because publishing copies an object from one bucket to another and the
        copy has to name its source. Nothing else in the API asks which bucket it is
        talking to, and nothing else should: keys stay opaque.
        """
        ...

    def put_object(
        self, key: str, data: bytes, content_type: str, *, cache_control: str | None = None
    ) -> StoredObject:
        """Write a small object whole. `cache_control`, where given, is stored on it as its
        `Cache-Control`, as for `upload_file`: a published generation's `tileset.json`,
        written last by the sidecar attach, says how long a browser may keep it."""
        ...

    def upload_file(
        self, key: str, source: Path, content_type: str, *, cache_control: str | None = None
    ) -> StoredObject:
        """Stream a file to an object, never holding it in memory: `put_object`'s mirror
        of `download_file`. A trained splat is ~248 B a gaussian with its SH rest -- 2 GB
        at the 8M the L4's budget allows -- which `put_object(read_bytes())` would load
        whole into a 2 GB worker.

        `cache_control` is stored on the object as its `Cache-Control`, which a copy
        carries with it: what a browser is told when it fetches the published copy."""
        ...

    def get_object(self, key: str) -> bytes: ...

    def open_object(self, key: str) -> ObjectBody:
        """One streaming GET. The caller closes the body, including on early exits."""
        ...

    def get_object_tail(self, key: str, max_bytes: int) -> tuple[bytes, int]:
        """The last `max_bytes` of an object, and the object's whole size, in one ranged GET.

        For reading the end of something unbounded -- a step log -- without holding all of
        it: `get_object` on a run's log is the whole log in memory, per request.
        """
        ...

    def get_object_range(self, key: str, start: int, length: int) -> bytes:
        """At most `length` bytes of an object from byte `start`, in one ranged GET; fewer
        at its end, none from past it.

        For reading a few boxes out of a 12 GB video (`services/video_location.py`) without
        downloading any of the rest. Never more than `length` bytes are taken from the
        response, whatever the server sends; an answer that is not the range asked for
        raises `RangeNotHonouredError`.
        """
        ...

    def download_file(self, key: str, target: Path) -> int:
        """Stream an object to a file and return its size, never holding it in memory.

        `get_object` returns the whole object as one `bytes`, which is right for a
        manifest and wrong for a 4 GB iPhone video on a worker with 2 GB of RAM: the
        process is killed before the first stage runs, and the job looks like a crash.
        """
        ...

    def head_object(self, key: str) -> StoredObject | None: ...

    def list_objects(
        self,
        prefix: str,
        *,
        continuation_token: str | None = None,
        max_keys: int = 1000,
    ) -> ObjectPage: ...

    def delete_object(self, key: str) -> None: ...

    def copy_object(
        self,
        source_bucket: str,
        source_key: str,
        key: str,
        *,
        content_type: str | None = None,
        cache_control: str | None = None,
    ) -> str | None:
        """Copy an object into this storage from another bucket (or this one), server
        side, and return the copy's ETag where the store reports one.

        The bytes never come back to this process, which is the entire point: a packaged
        tileset is hundreds of megabytes and `get_object` returns them all at once. Both
        buckets are reached with the same credentials and the same endpoint, which is
        what makes one `CopyObject` legal across them.

        With neither keyword the copy keeps the source's metadata (content type and
        Cache-Control included); with either, the copy has exactly what is given. One
        request: a store that answered is a store that has the object, so nothing reads
        it back.
        """
        ...

    def public_url(self, key: str) -> str: ...

    def create_multipart(self, key: str, content_type: str) -> str: ...

    def presign_part(
        self,
        key: str,
        upload_id: str,
        part_number: int,
        *,
        content_length: int | None = None,
        expires_in: int = DEFAULT_EXPIRES_IN,
    ) -> str: ...

    def complete_multipart(
        self, key: str, upload_id: str, parts: Sequence[MultipartPart]
    ) -> StoredObject: ...

    def has_parts(self, key: str, upload_id: str) -> bool: ...

    def abort_under(self, prefix: str) -> bool: ...

    def abort_multipart(self, key: str, upload_id: str) -> None: ...

    def presign_get(self, key: str, *, expires_in: int = DEFAULT_EXPIRES_IN) -> str: ...

    def presign_put(
        self, key: str, content_type: str, *, expires_in: int = DEFAULT_EXPIRES_IN
    ) -> str: ...


def normalise_etag(etag: str) -> str:
    """Strip S3's surrounding double quotes from an ETag."""
    return etag.strip('"')


def quote_etag(etag: str) -> str:
    """Put S3's surrounding double quotes back, for sending in a request."""
    return f'"{normalise_etag(etag)}"'


def invalid_multipart(error: Exception) -> bool:
    """Only an explicit rejection of this upload makes a retry pointless."""
    from botocore.exceptions import ClientError

    return isinstance(error, ClientError) and error.response.get("Error", {}).get("Code") in {
        "NoSuchUpload",
        "InvalidPart",
        "InvalidPartOrder",
        "EntityTooSmall",
    }


class RetryUploadError(TimeoutError):
    """The same upload can be completed again without allocating a new recording."""


def finish_upload(
    storage: ObjectStorage,
    key: str,
    upload_id: str,
    parts: Sequence[MultipartPart],
    *,
    retryable: bool,
) -> StoredObject:
    from botocore.exceptions import ClientError

    try:
        return storage.complete_multipart(key, upload_id, parts)
    except Exception as error:
        if not retryable:
            raise
        if (
            isinstance(error, ClientError)
            and error.response.get("Error", {}).get("Code") == "NoSuchUpload"
        ):
            # Complete may have succeeded before a timeout reading its response. Only
            # consult the same database-owned object key. Callers still check its size.
            try:
                stored = storage.head_object(key)
            except Exception:
                raise RetryUploadError from None
            if stored is not None:
                return stored
        if invalid_multipart(error):
            raise
        raise RetryUploadError from None
