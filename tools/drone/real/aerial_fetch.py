"""JB3D non-LiDAR flight. Accept only its video and COLMAP calibration and poses."""

import hashlib
import shutil
import stat
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use python -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch import DATA, space

ROOT = DATA / "jb3d"
CLIP = ROOT / "Flight_to_tower"
FILES = {"video.MP4", "images_30fps.txt", "cameras.txt"}
URL = "https://zenodo.org/records/22787920/files/Flight_to_tower.zip?download=1"


def selected(info):
    parts = info.filename.rstrip("/").split("/")
    mode = info.external_attr >> 16
    if any(p in ("", ".", "..") or "\\" in p for p in parts) or stat.S_IFMT(
        mode
    ) not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ValueError("unexpected zip path or type")
    if parts[-1] in FILES and not info.is_dir():
        return parts[-1]


def download():
    ROOT.mkdir(parents=True, exist_ok=True)
    if CLIP.is_dir() and all((CLIP / name).is_file() for name in FILES):
        return
    used = sum(p.lstat().st_blocks * 512 for p in DATA.rglob("*"))
    space(used + 700_000_000)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        path = Path(tmp) / "clip.zip"
        target = Path(tmp) / "extract"
        target.mkdir()
        digest = hashlib.md5(usedforsecurity=False)
        with urllib.request.urlopen(URL, timeout=90) as src, path.open("xb") as out:
            while block := src.read(1024 * 1024):
                if out.tell() + len(block) > 335_000_000:
                    raise ValueError("oversized flight")
                space(used + out.tell() + len(block))
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != "97e1a88ec17e0ede0fa2dd25bfb689e3":
            raise ValueError("JB3D checksum mismatch")
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                name = selected(info)
                if not name:
                    continue
                used += info.file_size + 4096
                space(used + path.stat().st_size)
                with z.open(info) as src, (target / name).open("xb") as out:
                    shutil.copyfileobj(src, out)
                if (target / name).stat().st_size != info.file_size:
                    raise ValueError("incomplete flight")
        if {f.name for f in target.iterdir()} != FILES:
            raise ValueError("incomplete JB3D file list")
        path.unlink()
        target.rename(CLIP)


if __name__ == "__main__":
    download()
