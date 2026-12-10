"""Fetch every asset in tools/film/assets.toml into ~/.cache/hex-film/assets and check its sha256.

Runs under any Python 3.11+ (plain `python3`, or Blender's own). Downloads are data only: nothing
fetched is ever executed. A file already in the cache with the right hash is kept; a wrong hash is
an error, never silently replaced.

    python3 tools/film/blender/world/fetch_assets.py [--cache DIR] [--check]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tomllib
import urllib.request
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / "assets.toml"
DEFAULT_CACHE = Path(
    os.environ.get("HEX_FILM_ASSETS", Path.home() / ".cache/hex-film/assets")
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(path: Path = MANIFEST) -> list[dict]:
    with path.open("rb") as f:
        assets = tomllib.load(f).get("asset", [])
    for a in assets:
        if a.get("licence") != "CC0-1.0":
            raise SystemExit(
                f"{a['file']}: licence {a.get('licence')!r} is not CC0-1.0"
            )
    return assets


def fetch(cache: Path = DEFAULT_CACHE, check_only: bool = False) -> int:
    bad = 0
    for a in load_manifest():
        dest = cache / a["file"]
        if dest.exists() and sha256(dest) == a["sha256"]:
            print(f"ok      {a['file']}")
            continue
        if dest.exists():
            print(
                f"MISMATCH {a['file']} (cached file has another hash; delete it to refetch)"
            )
            bad += 1
            continue
        if check_only:
            print(f"missing {a['file']}")
            bad += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(
            a["url"], headers={"User-Agent": "hex-film-fetch/1"}
        )
        with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        got = sha256(tmp)
        if got != a["sha256"]:
            tmp.unlink()
            print(f"BAD HASH {a['file']}: got {got}")
            bad += 1
            continue
        tmp.rename(dest)
        print(f"fetched {a['file']}")
    return bad


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    p.add_argument("--check", action="store_true", help="verify only, download nothing")
    args = p.parse_args()
    sys.exit(1 if fetch(args.cache, args.check) else 0)


if __name__ == "__main__":
    main()
