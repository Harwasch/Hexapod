"""Run with python -I. Stream only the named TUM sequence payloads."""

import gzip
import hashlib
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

DATA = Path.home() / ".cache/drone-scan/data"
TUM = DATA / "tum"
SIZES = {
    "1_xyz": 448204271,
    "1_rpy": 410268381,
    "1_desk": 344011403,
    "1_room": 782381450,
    "1_desk2": 349445005,
    "1_floor": 734599281,
    "3_nostructure_notexture_far": 194031752,
    "2_large_with_loop": 2854319051,
}


SHA256 = {
    "1_desk2": "a569e4cb453a3cd9285bc985fcb109e65f055c75b33a4b155acd9a68d96b77d2",
    "1_floor": "16f8e7f13e0fc3983711b5d9db8ee663c73a5e29225b64dbe5ccaa9257e082bb",
    "1_desk": "e983d6830916e66dc4a46a71368046b149b283de87769690e7aa4e0b9483530c",
    "1_room": "5ace47a1d2e53696bc939a84999293a04a7226958e848a609666691fd3cc38da",
    "1_rpy": "78103722a25873dbbb4de027eaa8c810a6382100691f02b6cf95c3adc91c4ac1",
    "1_xyz": "a0236d97b8c30cd93b653656d2b6c293ff7c982a4130ef2a1a8beecdb124ef98",
    "2_large_with_loop": "03e3dbd0ca859440d0547918a5cb2ab95af002ef505833e6de393a5edb84aa1d",
    "3_nostructure_notexture_far": "223fa14e7c8ed4dc2ee7f4992ef28cdea317b3ebb4e7e25d8b84e51ac0f8f608",
}


def space(used):
    if used > 7_950_000_000 or shutil.disk_usage(DATA).free < 20_050_000_000:
        raise OSError("recording quota or free space floor")


def member(info, root):
    parts = info.name.split("/")
    if parts[0] != root or any(x in ("", ".", "..") or "\\" in x for x in parts):
        raise ValueError("unsafe archive path")
    if info.isdir():
        return
    if (
        not info.isreg()
        or info.issparse()
        or not 0 < info.size <= (2_000_000 if info.name.endswith(".png") else 5_000_000)
    ):
        raise ValueError("unexpected archive member")
    name = "/".join(parts[1:])
    if re.fullmatch(r"(rgb|depth)/[0-9]+\.[0-9]+\.png|groundtruth\.txt", name):
        return name


class Stream:
    def __init__(self, source, size):
        self.source, self.left = source, size
        self.sha = hashlib.sha256()

    def read(self, size):
        chunk = self.source.read(min(self.left + 1, size))
        self.left -= len(chunk)
        if self.left < 0:
            raise ValueError("oversize archive")
        self.sha.update(chunk)
        return chunk


def fetch(seq, size):
    root = f"rgbd_dataset_freiburg{seq}"
    url = f"https://webshare.cvg.cit.tum.de/g/rgbd/dataset/freiburg{seq[0]}/{root}.tgz"
    target = TUM / seq
    if target.is_symlink():
        raise ValueError("unexpected cache symlink")
    if (target / "sha256").is_file():
        if (target / "sha256").read_text() != SHA256[seq]:
            raise ValueError("wrong archive version")
        return
    used = sum(f.lstat().st_blocks * 512 for f in DATA.rglob("*"))
    space(used + size)
    print("fetch", seq, flush=True)
    with tempfile.TemporaryDirectory(dir=TUM) as tmp:
        folder = Path(tmp) / "recording"
        for kind in ("rgb", "depth"):
            (folder / kind).mkdir(parents=True)
        with urllib.request.urlopen(url, timeout=90) as source:
            if source.url != url or int(source.headers["Content-Length"]) != size:
                raise ValueError("unexpected response")
            raw = Stream(source, size)
            with (
                gzip.GzipFile(fileobj=raw) as gz,
                tarfile.open(fileobj=gz, mode="r|") as archive,
            ):
                total = 0
                for i, info in enumerate(archive):
                    name = member(info, root)
                    total += info.size
                    if i > 20000 or total > size * 1.2:
                        raise ValueError("excessive expansion")
                    if not name:
                        continue
                    used += info.size + 4096
                    space(used)
                    with (folder / name).open("xb") as out:
                        shutil.copyfileobj(archive.extractfile(info), out)
                        if out.tell() != info.size:
                            raise ValueError("short read")
                if len(gz.read(65537)) > 65536 or raw.left:
                    raise ValueError("trailing or missing data")
        if not (folder / "groundtruth.txt").is_file() or any(
            not any((folder / k).iterdir()) for k in ("rgb", "depth")
        ):
            raise ValueError("incomplete recording")
        digest = raw.sha.hexdigest()
        if digest != SHA256[seq]:
            raise ValueError("archive changed")
        print(seq, digest, flush=True)
        (folder / "sha256").write_text(digest)
        folder.rename(target)


if __name__ == "__main__":
    if not sys.flags.isolated:
        raise SystemExit("use python -I")
    TUM.mkdir(parents=True, exist_ok=True)
    for seq, size in SIZES.items():
        fetch(seq, size)
