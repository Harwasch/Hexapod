from __future__ import annotations


class NotFoundError(Exception):
    """A 404. `code`, where given, says machine-readably why (`sim_pending`)."""

    def __init__(self, resource: str, identifier: object, *, code: str | None = None) -> None:
        super().__init__(f"{resource} {identifier} not found")
        self.resource = resource
        self.identifier = identifier
        self.code = code


class ConflictError(Exception):
    """A request the resource's current state refuses. A 409.

    `code`, where the service gives one, is a machine-readable reason, answered as the
    Problem's `code` so a client can branch on it rather than on the words of `detail`:
    the sidecar attach's `tiles_changed`, `busy` and `not_attachable`
    (`app/services/attach.py`).
    """

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class GoneError(Exception):
    """A resource that existed and cannot come back, or an upload that expired. A 410.

    `code` is machine-readable (`upload_expired`, `purge_due`) so a client can stop
    retrying and start over.
    """

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class ForbiddenError(Exception):
    """An authenticated credential does not grant this operation."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class KeysUnavailableError(Exception):
    """No usable signing keys during a transient fetch failure."""


class UnauthorizedError(Exception):
    """Missing or rejected credentials. Clients may act on an explicit reason code."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class InvalidInputError(ValueError):
    """A request that is well-formed but asks for something that cannot be: a recipe that
    does not exist, a stage a run does not have, a window past the last part. A 422.

    The API used to turn *every* `ValueError` into a 422, which made a bug -- a failed
    `int()`, a pydantic model rejecting a row the database already held -- look like the
    caller's mistake, with the bug's own message as the explanation and no log line at
    all. Now only this is a 422 (with `UrlValidationError` and request validation), and any
    other `ValueError` is a logged 500. It subclasses `ValueError` so that code catching
    `ValueError` around a service call (the phone's Refine) keeps working unchanged.
    """

    def __init__(self, *message: object, code: str | None = None) -> None:
        super().__init__(*message)
        self.code = code
