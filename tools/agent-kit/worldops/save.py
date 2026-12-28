"""Save ordinary work files only. Authentication lives outside the work directory."""

import io
import os
import tarfile
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO

from worldops.client import KitError, Place, Row, success

LIMIT = 200_000_000


class WorkFile(io.BufferedReader):
    """Check the exact stream tar reads, including keys spanning a block boundary."""

    def __init__(self, path: Path, key: str, target: BinaryIO):
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        super().__init__(io.FileIO(fd, "rb"))
        self.key = key.encode()
        self.tail = b""
        self.target = target

    def read(self, size: int | None = -1, /) -> bytes:
        if self.target.tell() >= LIMIT:
            raise KitError("Save must be under 200 MB")
        data = super().read(size)
        if self.key in self.tail + data:
            raise KitError("Place key found in work folder")
        self.tail = (self.tail + data)[-len(self.key) :]
        return data


def work_files(target: BinaryIO, key: str) -> int:
    config = os.getenv("CLAUDE_CONFIG_DIR")
    private = Path(config).resolve() if config else None
    if private and Path.cwd().is_relative_to(private):
        raise KitError("Cannot save the login directory")
    with tarfile.open(fileobj=target, mode="w:gz", compresslevel=3) as archive:
        for root, dirs, names in Path(".").walk():
            dirs[:] = [
                d
                for d in dirs
                if not d.startswith(".")
                and d != "__pycache__"
                and root / d != Path("training")
                and (root / d).resolve() != private
            ]
            for name in names:
                path = root / name
                if (
                    name.startswith(".")
                    or name.lower() in {"credentials.json", "auth.json"}
                    or path.is_symlink()
                    or not path.is_file()
                    or path.stat().st_nlink != 1
                ):
                    continue
                if key in str(path):
                    raise KitError("Place key found in work folder")
                with WorkFile(path, key, target) as source:
                    info = archive.gettarinfo(name=str(path), arcname=str(path))
                    if not info.isfile() or not os.path.samestat(
                        path.stat(), os.fstat(source.fileno())
                    ):
                        continue
                    archive.addfile(info, source)
                if target.tell() >= LIMIT:
                    raise KitError("Save must be under 200 MB")
    size = target.tell()
    if size >= LIMIT:
        raise KitError("Save must be under 200 MB")
    target.seek(0)
    return size


def save(api: Place) -> Row:
    with TemporaryFile() as target:
        size = work_files(target, api.key)
        url = api.save_url()
        response = api.http.put(url, content=target, headers={"Content-Length": str(size)})
        success(response)
    return {"savedBytes": size}
