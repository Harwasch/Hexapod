"""Attach sidecars to a scan through the API: stage the files, then ask for a new generation.

Every workflow that publishes something beside a scan's tiles -- objects
(publish-instances.yml), an inferred fill (publish-fill.yml), a collision grid
(collision-backfill.yml), the streamed LOD (streamed-lod-backfill.yml), a plant rig
(living-plants.yml) -- does it through this one script, which does it the one way there is
(docs/DEPLOYMENT.md, "Sidecars: one publisher"; docs/SCENE_OBJECTS.md section 8):

1. the files are uploaded to the **private** bucket under
   ``staging/assets/<asset id>/<token>/``, laid out exactly as they should sit beside
   ``tileset.json`` (the token is the workflow run and its attempt);
2. ``POST /api/v1/assets/<asset id>/sidecars`` asks the API to cut a new generation: the
   asset's current tiles and every sidecar they already have, copied server side, the staged
   files beside them, ``tileset.json`` with the merged root extras written last, and the
   asset repointed under a row lock. Nothing here writes the public bucket or a
   ``tileset.json``.

A workflow's build job writes the request beside the files as ``attach.json`` (``manifest``)
-- the asset, the tileset URL the files were computed against, the files, the root extras --
so the review artifact says exactly what will be sent; its publish job runs ``attach`` on
that directory. Subcommands::

    attach_sidecars.py resolve --asset <uuid>                   # the asset's CURRENT url
    attach_sidecars.py resolve --scan camp --legacy-url <url>   # a scan by name
    attach_sidecars.py manifest DIR --asset <uuid> --based-on <url> [--extras JSON]
                                    [--rig-url rig.json]
    attach_sidecars.py attach DIR                               # stage, POST, report

``resolve`` prints ``{"assetId", "url", "name"}``. ``attach`` exits 0 when the asset moved
to the new generation, 3 on a 409 whose ``code`` is ``tiles_changed`` (the tiles changed under
the run: compute again on the asset's current tiles), and 1 on anything else -- with the
API's own detail -- after retrying a 409 whose ``code`` is ``busy``.

Environment: ``TWIN_API_URL`` (the API's origin; ``--api``), and for ``attach``
``API_WRITE_TOKEN`` and the private bucket -- ``OBJECT_STORAGE_ENDPOINT_URL``,
``OBJECT_STORAGE_ACCESS_KEY``, ``OBJECT_STORAGE_SECRET_KEY``, ``OBJECT_STORAGE_BUCKET`` --
plus ``GITHUB_RUN_ID`` and ``GITHUB_RUN_ATTEMPT`` for the staging token where a workflow
runs it. ``resolve --scan`` reads the scan-to-asset map from ``SCAN_ASSET_IDS`` (JSON,
``{"camp": "<asset id>", ...}``).

Standard library, and boto3 for the upload (imported only by ``attach``, which a workflow
runs with ``uv run --with boto3``): the tests drive it with a stub bucket and a stub API.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_API = "https://twin-api.fly.dev"
USER_AGENT = "hexapod-attach-sidecars/1"
MANIFEST = "attach.json"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# What the API accepts, checked here first so a mistake fails before anything is uploaded
# (apps/api/app/services/sidecars.py; tests/test_attach_sidecars.py reads them from there).
STAGING_ROOT = "staging/assets"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
MAX_DEPTH = 6
MAX_PATH = 512
SIDECAR_TYPES: dict[str, str] = {
    "json": "application/json",
    "glb": "model/gltf-binary",
    "bin": "application/octet-stream",
    "emb": "application/octet-stream",
    "f32": "application/octet-stream",
    "u8": "application/octet-stream",
    "webp": "image/webp",
}
MAX_SIDECAR_FILES = 5_000
MAX_SIDECAR_BYTES = 1024**3
MAX_ATTACH_BYTES = 8 * 1024**3
#: A split rewrites the scan's tiles; it is a new tileset, not files beside one.
NOT_ATTACHABLE = ("objects/", "fills/")

#: An attach holds the asset for seconds per thousand tiles; the API's own lock wait is 60 s.
POST_TIMEOUT_S = 900
#: A 409 because another attach (or a worker's publish) holds the asset is retried.
BUSY_RETRIES = 4
BUSY_WAIT_S = 30.0
#: The API's machine-readable reasons for a 409, its Problem's `code`
#: (app/services/attach.py; tests/test_attach_sidecars.py reads them from there). Every
#: other 409 -- an asset that is not a run's 3D Tiles, a directory too big to copy -- is
#: `not_attachable`, and neither waiting nor computing again would change it.
BUSY = "busy"
TILES_CHANGED_CODE = "tiles_changed"
#: `attach`'s exit status for a 409 that means the tiles changed under the run.
TILES_CHANGED = 3


class AttachError(SystemExit):
    """A refusal with a message for the workflow log, and the exit status it ends with.

    A `SystemExit`, so a workflow's inline Python that calls `resolve_scan` ends with it
    unhandled; the message is printed when it is raised, because the interpreter prints
    nothing for an exit status.
    """

    def __init__(self, message: str, status: int = 1) -> None:
        print(f"attach_sidecars: {message}", file=sys.stderr)
        super().__init__(status)
        self.message = message

    def __str__(self) -> str:
        return self.message


# --- the API ---------------------------------------------------------------------------


def api_url(api: str | None) -> str:
    return (api or os.environ.get("TWIN_API_URL") or DEFAULT_API).rstrip("/")


def _signed(request: urllib.request.Request) -> urllib.request.Request:
    """The API's scans are closed to signed-out reads (docs/SCAN_LOCKDOWN.md): send
    ``API_WRITE_TOKEN`` to it when set. Unredirected, so a file's bucket never sees it."""
    token = os.environ.get("API_WRITE_TOKEN", "")
    if token and "/api/v1/" in urllib.parse.urlsplit(request.full_url).path:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def get_json(url: str) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(_signed(request), timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise AttachError(f"GET {url}: {error.code} {_body(error)}") from error
    except urllib.error.URLError as error:
        raise AttachError(f"GET {url}: {error.reason}") from error


def resolve_asset(asset_id: str, *, api: str | None = None) -> dict[str, str]:
    """The asset and its **current** tileset URL: what sidecars are computed against now.

    Not a URL remembered from elsewhere (infra/modal/segment.py `SCANS`): once anything has
    been attached, or a run republished, the asset points at a generation of its own.
    """
    if not UUID.match(asset_id):
        raise AttachError(f"{asset_id!r} is not an asset id (a UUID)")
    asset = get_json(f"{api_url(api)}/api/v1/assets/{asset_id}")
    source = asset.get("source") if isinstance(asset, dict) else None
    url = source.get("url") if isinstance(source, dict) else None
    if not isinstance(source, dict) or source.get("type") != "3d-tiles-url" or not url:
        raise AttachError(f"asset {asset_id} is not a 3D Tiles URL, so it has no sidecars")
    return {"assetId": asset_id, "url": str(url), "name": str(asset.get("name", ""))}


def scan_assets(raw: str | None = None) -> dict[str, str]:
    """The scan-to-asset map: `raw`, else `SCAN_ASSET_IDS`, as a JSON object."""
    text = raw if raw is not None else os.environ.get("SCAN_ASSET_IDS", "")
    if not text.strip():
        return {}
    try:
        mapping = json.loads(text)
    except ValueError as error:
        raise AttachError(f"SCAN_ASSET_IDS is not JSON: {error}") from error
    if not isinstance(mapping, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()
    ):
        raise AttachError('SCAN_ASSET_IDS must be a JSON object, {"<scan>": "<asset id>"}')
    return mapping


def resolve_scan(
    scan: str,
    *,
    legacy_url: str | None = None,
    api: str | None = None,
    mapping: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """A scan's asset by its short name (infra/modal/segment.py `SCANS`), and its current URL.

    The asset id comes from the map (`SCAN_ASSET_IDS`). Where the map has no entry, the API's
    asset list is searched for the one gaussian-splat asset whose tileset is the scan's run
    (`runs/<job>/...` in `legacy_url`, at the legacy prefix or in a generation cut from it);
    anything but exactly one is a refusal that says what to set.
    """
    found = (mapping if mapping is not None else scan_assets()).get(scan)
    if found:
        return {**resolve_asset(found, api=api), "scan": scan}
    job = re.search(r"/runs/([0-9a-f-]{36})/", legacy_url or "")
    hint = (
        f"set the repository variable SCAN_ASSET_IDS to a JSON object naming it, "
        f'{{"{scan}": "<asset id>"}} (GET {api_url(api)}/api/v1/assets lists them)'
    )
    if job is None:
        raise AttachError(f"no asset id for scan {scan!r}: {hint}")
    assets = get_json(f"{api_url(api)}/api/v1/assets")
    candidates = [
        asset
        for asset in (assets if isinstance(assets, list) else [])
        if isinstance(asset, dict)
        and asset.get("representation") == "gaussian-splat"
        and isinstance(asset.get("source"), dict)
        and asset["source"].get("type") == "3d-tiles-url"
        and f"/runs/{job[1]}/" in str(asset["source"].get("url", ""))
    ]
    if len(candidates) != 1:
        raise AttachError(
            f"no asset id for scan {scan!r}, and {len(candidates)} assets show its run "
            f"{job[1]}: {hint}"
        )
    print(
        f"attach_sidecars: scan {scan!r} is asset {candidates[0]['id']} (found by its run; "
        "SCAN_ASSET_IDS would make it explicit)",
        file=sys.stderr,
    )
    return {**resolve_asset(str(candidates[0]["id"]), api=api), "scan": scan}


# --- what may be staged -----------------------------------------------------------------


def check_name(rel: str) -> str:
    """`rel` if the API will take a staged file of that name, else `AttachError`."""
    parts = rel.split("/")
    if (
        not rel
        or len(rel) > MAX_PATH
        or len(parts) > MAX_DEPTH
        or not all(SEGMENT.fullmatch(part) for part in parts)
    ):
        raise AttachError(
            f"{rel!r} is not a plain path beside tileset.json (letters, digits, '.', '_' and "
            f"'-' in at most {MAX_DEPTH} segments, none starting with '.')"
        )
    extension = parts[-1].rsplit(".", 1)[-1].lower() if "." in parts[-1] else ""
    if extension not in SIDECAR_TYPES:
        raise AttachError(f"{rel!r}: a sidecar's extension must be one of {sorted(SIDECAR_TYPES)}")
    if rel == "tileset.json":
        raise AttachError("tileset.json is written by the API, from `extras`; do not stage it")
    if rel.startswith(NOT_ATTACHABLE):
        raise AttachError(
            f"{rel!r}: a split rewrites the scan's tiles and cannot be attached beside them"
        )
    return rel


def files_under(directory: Path, *, allow_none: bool = False) -> list[str]:
    """Every file under `directory` but the manifest, relative and sorted, each checked.
    None is refused unless `allow_none` (only a withdrawal of variants stages nothing)."""
    found = sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and path.relative_to(directory).as_posix() != MANIFEST
    )
    for rel in found:
        check_name(rel)
    if not found and not allow_none:
        raise AttachError(f"{directory} holds nothing to attach")
    if len(found) > MAX_SIDECAR_FILES:
        raise AttachError(f"{len(found)} files; one attach may hold {MAX_SIDECAR_FILES}")
    total = 0
    for rel in found:
        size = (directory / rel).stat().st_size
        if size > MAX_SIDECAR_BYTES:
            raise AttachError(f"{rel} is {size:,} bytes; a sidecar may be {MAX_SIDECAR_BYTES:,}")
        total += size
    if total > MAX_ATTACH_BYTES:
        raise AttachError(f"{total:,} bytes in all; one attach may hold {MAX_ATTACH_BYTES:,}")
    return found


#: The bake-off's systems (`extras.variants.<system>`) and what a variant's entry points at.
VARIANT_SYSTEMS = {"objects": "instances", "fill": "inferredLayers", "skins": "skin"}
VARIANT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")


def variant_folder(system: str, name: str) -> str:
    """Where a variant's files sit beside `tileset.json`: `variants/<system>/<name>/`."""
    if system not in VARIANT_SYSTEMS:
        raise AttachError(f"{system!r} is not one of {sorted(VARIANT_SYSTEMS)}")
    if not VARIANT_NAME.fullmatch(name):
        raise AttachError(f"variant name {name!r} is not lower-case letters, digits and '-'")
    return f"variants/{system}/{name}/"


def with_variant(current: Any, system: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    """The root's `extras.variants` with `entry` registered under `system`: it replaces the
    entry of its `name` there, or is added after the others. Every other system's entries,
    and the other variants of this one, are kept as they are. The API replaces an extras
    key whole, so the attach sends this whole value, read from the tileset it binds to."""
    name = str(entry.get("name", ""))
    variant_folder(system, name)
    variants = {k: list(v) for k, v in dict(current or {}).items() if isinstance(v, list)}
    listed = [e for e in variants.get(system, []) if isinstance(e, dict)]
    found = False
    for k, other in enumerate(listed):
        if other.get("name") == name:
            listed[k] = dict(entry)
            found = True
    if not found:
        listed.append(dict(entry))
    variants[system] = listed
    return variants


def without_variant(current: Any, system: str, name: str) -> dict[str, Any]:
    """`with_variant`'s inverse: the root's `extras.variants` without the entry of `name`
    under `system`. Every other entry of that system and every other system are kept as they
    are; the system's key goes only when that leaves it empty. An empty result means no
    variants at all (the attach then removes the key)."""
    variant_folder(system, name)
    variants = {k: list(v) for k, v in dict(current or {}).items() if isinstance(v, list)}
    if system not in variants:
        return variants
    kept = [e for e in variants[system] if not (isinstance(e, dict) and e.get("name") == name)]
    if kept:
        variants[system] = kept
    else:
        del variants[system]
    return variants


def variant_changes(manifest: Mapping[str, Any]) -> list[tuple[str, str, Any]]:
    """The manifest's changes to `extras.variants`, in order: `("with", system, entry)` for
    each entry registered (`variant`, `register`), then `("without", system, name)` for each
    withdrawn (`withdraw`)."""
    changes: list[tuple[str, str, Any]] = []
    variant = manifest.get("variant")
    if variant is not None:
        changes.append(("with", variant["system"], variant["entry"]))
    for item in manifest.get("register") or []:
        changes.append(("with", item["system"], item["entry"]))
    for item in manifest.get("withdraw") or []:
        changes.append(("without", item["system"], item["name"]))
    return changes


def changed_variants(
    current: Any, changes: Sequence[tuple[str, str, Any]]
) -> dict[str, Any] | None:
    """`current` (a root's `extras.variants`) with `changes` (`variant_changes`) applied; None
    when no system is left, so the attach removes the key rather than send an empty one."""
    variants = {k: list(v) for k, v in dict(current or {}).items() if isinstance(v, list)}
    for kind, system, value in changes:
        if kind == "with":
            variants = with_variant(variants, system, value)
        else:
            variants = without_variant(variants, system, value)
    return variants or None


def write_manifest(
    directory: Path,
    *,
    asset_id: str,
    based_on: str,
    extras: Mapping[str, Any] | None = None,
    rig_url: str | None = None,
    variant: tuple[str, Mapping[str, Any]] | None = None,
    register: Sequence[tuple[str, Mapping[str, Any]]] = (),
    withdraw: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    """`attach.json` for the files under `directory`: the request `attach` will send.

    `variant` (`(system, entry)`, the bake-offs) and `register` (several): the entries are
    registered in the root's `extras.variants` (`with_variant`) by `attach`, from the asset's
    tileset as it is at the moment of the request -- not as it was when this was built -- so
    a variant attached by another run in between is kept. `withdraw` (`(system, name)`s)
    takes entries off the same way (`without_variant`); a withdrawal alone stages no files.
    `extras.variants` here is that merge as of now, for review: `attach` replaces it, and a
    manifest that sets `extras.variants` without one of these is refused (it would send a
    stale whole value over every other bake-off's entries)."""
    if not UUID.match(asset_id):
        raise AttachError(f"{asset_id!r} is not an asset id (a UUID)")
    if not based_on.startswith(("https://", "http://")):
        raise AttachError(f"basedOn must be the tileset's URL, not {based_on!r}")
    manifest: dict[str, Any] = {
        "assetId": asset_id,
        "basedOn": based_on,
        "files": files_under(directory, allow_none=bool(withdraw)),
        "extras": dict(extras or {}),
    }
    if rig_url is not None:
        manifest["rigUrl"] = check_name(rig_url)
    if variant is not None:
        system, entry = variant
        with_variant(None, system, entry)  # checks the system and the name
        manifest["variant"] = {"system": system, "entry": dict(entry)}
    if register:
        for system, entry in register:
            with_variant(None, system, entry)
        manifest["register"] = [{"system": s, "entry": dict(e)} for s, e in register]
    if withdraw:
        for system, name in withdraw:
            variant_folder(system, name)
        manifest["withdraw"] = [{"system": s, "name": n} for s, n in withdraw]
    _check_variants(manifest, directory / MANIFEST)
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def _check_variants(manifest: Mapping[str, Any], path: Path) -> None:
    """A manifest's variant changes are well formed, and `extras.variants` is only ever sent
    as their merge at the request (never a value computed earlier); an attach that stages
    nothing is a withdrawal of variants and nothing else."""
    variant = manifest.get("variant")
    if variant is not None and (
        not isinstance(variant, dict)
        or not isinstance(variant.get("entry"), dict)
        or variant.get("system") not in VARIANT_SYSTEMS
    ):
        raise AttachError(f"{path}'s variant is not {{system, entry}}")
    register = manifest.get("register")
    if register is not None and (
        not isinstance(register, list)
        or not all(
            isinstance(r, dict)
            and r.get("system") in VARIANT_SYSTEMS
            and isinstance(r.get("entry"), dict)
            for r in register
        )
    ):
        raise AttachError(f"{path}'s register is not a list of {{system, entry}}")
    withdraw = manifest.get("withdraw")
    if withdraw is not None and (
        not isinstance(withdraw, list)
        or not withdraw
        or not all(
            isinstance(w, dict)
            and w.get("system") in VARIANT_SYSTEMS
            and isinstance(w.get("name"), str)
            for w in withdraw
        )
    ):
        raise AttachError(f"{path}'s withdraw is not a list of {{system, name}}")
    changes = variant is not None or bool(register) or bool(withdraw)
    extras = manifest.get("extras") or {}
    if "variants" in extras and not changes:
        raise AttachError(
            f"{path} sets extras.variants without a variant to register or withdraw: the "
            "attach must merge variants into the tileset as it is at the request"
        )
    if not manifest.get("files"):
        others = [k for k in extras if k != "variants"]
        if not withdraw or others or "rigUrl" in manifest:
            raise AttachError(
                f"{path} stages nothing: only a withdrawal of variants may, and nothing else"
            )


def read_manifest(directory: Path) -> dict[str, Any]:
    path = directory / MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AttachError(f"{path}: {error}") from error
    if not isinstance(manifest, dict) or not UUID.match(str(manifest.get("assetId", ""))):
        raise AttachError(f"{path} names no asset id")
    if not isinstance(manifest.get("basedOn"), str):
        raise AttachError(f"{path} names no basedOn URL")
    files = manifest.get("files")
    withdrawal = bool(manifest.get("withdraw"))
    if not isinstance(files, list) or files != files_under(directory, allow_none=withdrawal):
        raise AttachError(f"{path}'s files are not exactly the files beside it")
    if not isinstance(manifest.get("extras", {}), dict):
        raise AttachError(f"{path}'s extras are not an object")
    _check_variants(manifest, path)
    return manifest


def current_variants(asset_id: str, *, api: str | None = None) -> Any:
    """The asset's current tileset's `extras.variants` (None when it has none)."""
    tileset = get_json(resolve_asset(asset_id, api=api)["url"])
    root = tileset.get("root") if isinstance(tileset, dict) else None
    extras = root.get("extras") if isinstance(root, dict) else None
    return extras.get("variants") if isinstance(extras, dict) else None


# --- staging and the request ------------------------------------------------------------


def staging_token() -> str:
    run, attempt = os.environ.get("GITHUB_RUN_ID"), os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    token = f"{run}-{attempt}" if run else f"local-{secrets.token_hex(6)}"
    if not TOKEN.fullmatch(token):
        raise AttachError(f"{token!r} is not a staging token")
    return token


def s3_client() -> tuple[Any, str]:
    """The private bucket, from `OBJECT_STORAGE_*`."""
    names = (
        "OBJECT_STORAGE_ENDPOINT_URL",
        "OBJECT_STORAGE_ACCESS_KEY",
        "OBJECT_STORAGE_SECRET_KEY",
        "OBJECT_STORAGE_BUCKET",
    )
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        raise AttachError(f"missing {', '.join(missing)}: the private bucket stages the files")
    # Only `attach` needs it, and a workflow runs that with `uv run --with boto3`.
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "auto"),
    )
    return client, os.environ["OBJECT_STORAGE_BUCKET"]


def stage(s3: Any, bucket: str, prefix: str, directory: Path, files: list[str]) -> None:
    """Upload `files` under `prefix`, after removing anything else a failed try left there:
    the API attaches every object under the prefix and refuses one `files` does not name."""
    stale: list[str] = []
    token: str | None = None
    while True:
        page = s3.list_objects_v2(
            Bucket=bucket, Prefix=prefix, **({"ContinuationToken": token} if token else {})
        )
        stale += [
            item["Key"]
            for item in page.get("Contents", [])
            if item["Key"][len(prefix) :] not in files
        ]
        token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
        if token is None:
            break
    for start in range(0, len(stale), 1000):
        s3.delete_objects(
            Bucket=bucket,
            Delete={"Objects": [{"Key": key} for key in stale[start : start + 1000]]},
        )
    for rel in files:
        extension = rel.rsplit(".", 1)[-1].lower()
        s3.upload_file(
            str(directory / rel),
            bucket,
            prefix + rel,
            ExtraArgs={"ContentType": SIDECAR_TYPES[extension]},
        )
        print(f"staged {bucket}/{prefix}{rel}")


def post(url: str, body: Mapping[str, Any], token: str) -> tuple[int, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=POST_TIMEOUT_S) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, _body(error)
    except urllib.error.URLError as error:
        raise AttachError(f"POST {url}: {error.reason}") from error


def attach(
    directory: Path,
    *,
    api: str | None = None,
    s3: Any = None,
    bucket: str | None = None,
    write_token: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Stage `directory`'s files and attach them as its `attach.json` says; the response."""
    manifest = read_manifest(directory)
    token = write_token or os.environ.get("API_WRITE_TOKEN", "")
    if not token:
        raise AttachError("missing API_WRITE_TOKEN: the attach is a write")
    if s3 is None:
        s3, bucket = s3_client()
    assert bucket is not None
    asset_id = manifest["assetId"]
    prefix = f"{STAGING_ROOT}/{asset_id}/{staging_token()}/"
    stage(s3, bucket, prefix, directory, manifest["files"])

    body: dict[str, Any] = {
        "stagingPrefix": prefix,
        "basedOn": manifest["basedOn"],
        "files": manifest["files"],
        "extras": manifest.get("extras", {}),
    }
    if "rigUrl" in manifest:
        body["rigUrl"] = manifest["rigUrl"]
    url = f"{api_url(api)}/api/v1/assets/{asset_id}/sidecars"
    changes = variant_changes(manifest)
    for attempt in range(1, BUSY_RETRIES + 2):
        if changes:
            # The API replaces an extras key whole: merge into what is there now.
            current = current_variants(asset_id, api=api)
            body["extras"] = {**body["extras"], "variants": changed_variants(current, changes)}
        status, answer = post(url, body, token)
        if status == 200 and isinstance(answer, dict):
            report(answer)
            return answer
        code, detail = refusal(answer)
        if status == 409 and code == BUSY and attempt <= BUSY_RETRIES:
            print(f"attach_sidecars: the asset is busy ({detail}); again in {BUSY_WAIT_S:.0f} s")
            sleep(BUSY_WAIT_S)
            continue
        if status == 409 and code == TILES_CHANGED_CODE:
            raise AttachError(
                f"409 from {url}: {detail}. The asset's tiles are no longer the ones these "
                f"files were computed against ({manifest['basedOn']}); run the workflow again "
                "on its current tiles.",
                TILES_CHANGED,
            )
        raise AttachError(f"{status} from {url}" + (f" ({code})" if code else "") + f": {detail}")
    raise AttachError("unreachable")  # pragma: no cover - the loop returns or raises


def refusal(answer: Any) -> tuple[str | None, str]:
    """A refusal's `code` (None where it has none) and the API's own words for it: the
    Problem's `detail`, or the whole body where it has none (a request validation error's
    `errors`, a proxy's page)."""
    if isinstance(answer, dict):
        code = answer.get("code")
        detail = answer.get("detail")
        return (
            code if isinstance(code, str) else None,
            detail if isinstance(detail, str) else json.dumps(answer),
        )
    return None, answer if isinstance(answer, str) else json.dumps(answer)


def report(answer: Mapping[str, Any]) -> None:
    lines = [
        f"- asset moved to generation `{answer.get('generation')}`: {answer.get('url')}",
        f"- from {answer.get('previousUrl')}",
        (
            f"- attached {answer.get('attached')}, carried {answer.get('carried')}; "
            f"{answer.get('copied')} objects copied, {len(answer.get('staged') or [])} staged"
        ),
    ]
    if answer.get("dropped"):
        # Keyed by the ids of a kind this attach replaced, and not sent with it.
        flags = (answer.get("asset") or {}).get("sidecarFlags") or []
        reasons = {flag.get("kind"): flag.get("reason") for flag in flags}
        lines += [f"- dropped {name}: {reasons.get(name, '')}" for name in answer["dropped"]]
    if answer.get("removed"):
        lines.append(f"- not copied from the previous generation: {answer['removed']}")
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("### Sidecars attached\n\n" + "\n".join(lines) + "\n\n")


def _body(error: urllib.error.HTTPError) -> Any:
    try:
        text = error.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - a body that cannot be read is not the error
        return ""
    try:
        return json.loads(text)
    except ValueError:
        return text[:2000]


# --- the command line -------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", help=f"the API's origin (TWIN_API_URL, else {DEFAULT_API})")
    commands = parser.add_subparsers(dest="command", required=True)

    resolve = commands.add_parser("resolve", help="an asset and its current tileset URL")
    which = resolve.add_mutually_exclusive_group(required=True)
    which.add_argument("--asset", help="the asset's id")
    which.add_argument("--scan", help="a scan's short name (infra/modal/segment.py SCANS)")
    resolve.add_argument("--legacy-url", help="the scan's legacy URL, to find its run")
    resolve.add_argument("--out", type=Path, help="also write the answer here")

    manifest = commands.add_parser("manifest", help="write DIR/attach.json")
    manifest.add_argument("directory", type=Path)
    manifest.add_argument("--asset", required=True)
    manifest.add_argument("--based-on", required=True, help="the tileset URL they were made on")
    manifest.add_argument("--extras", default="{}", help="root extras to set, as JSON")
    manifest.add_argument("--extras-file", type=Path, help="... or read from this file")
    manifest.add_argument("--rig-url", help="set the asset's renderConfig.rigUrl")

    run = commands.add_parser("attach", help="stage DIR's files and attach them")
    run.add_argument("directory", type=Path)

    args = parser.parse_args(argv)
    if args.command == "resolve":
        found = (
            resolve_asset(args.asset, api=args.api)
            if args.asset
            else resolve_scan(args.scan, legacy_url=args.legacy_url, api=args.api)
        )
        text = json.dumps(found)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
    elif args.command == "manifest":
        raw = args.extras_file.read_text(encoding="utf-8") if args.extras_file else args.extras
        try:
            extras = json.loads(raw)
        except ValueError as error:
            raise AttachError(f"--extras is not JSON: {error}") from error
        if not isinstance(extras, dict):
            raise AttachError("--extras must be a JSON object")
        written = write_manifest(
            args.directory,
            asset_id=args.asset,
            based_on=args.based_on,
            extras=extras,
            rig_url=args.rig_url,
        )
        print(json.dumps(written, indent=1))
    else:
        attach(args.directory, api=args.api)
    return 0


if __name__ == "__main__":
    sys.exit(main())
