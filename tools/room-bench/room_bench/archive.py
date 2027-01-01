"""Host-only journal. A pending score never delays publishing a checkpoint."""

import hashlib
import json
import threading
import time
from pathlib import Path

from .model import Row, atomic


def archived(folder: Path, versions: list[Row], data: bytes) -> Path | None:
    digest = hashlib.sha256(data).hexdigest()
    for row in versions:
        if row["sha256"] == digest:
            return folder / str(row["proposal"])
        if row.get("savedSha256") == digest:
            return folder / str(row["file"])
    return None


def write_journal(folder: Path, rows: list[Row]) -> None:
    journal = "".join(json.dumps(row, allow_nan=False) + "\n" for row in rows)
    atomic(folder / "proposals.jsonl", journal.encode())


def verdict(reply: Row) -> Row:
    return {
        "judge": "accepted" if reply["kept"] else "refused",
        **{k: reply[k] for k in ("score", "before", "worst")},
    }


class Archive:
    def __init__(self, folder: Path):
        self.folder = folder
        (folder / "proposals").mkdir()
        self.files: dict[str, Path] = {}
        self.rows: list[Row] = []
        self.lock = threading.Lock()

    def _store(self, name: str, data: bytes) -> str:
        path = self.folder / name
        digest = hashlib.sha256(data).hexdigest()
        atomic(path, data, link=self.files.get(digest))
        self.files.setdefault(digest, path)
        return digest

    def _flush(self) -> None:
        write_journal(self.folder, self.rows)

    def submit(self, data: bytes, **initial: object) -> Row:
        with self.lock:
            order = len(self.rows) + 1
            name = f"proposals/{order:03}.glb"
            row: Row = {
                "order": order,
                "time": time.time(),
                "proposal": name,
                "sha256": self._store(name, data),
                "file": name,
                "kept": False,
                "judge": "not scored",
                **initial,
            }
            self.rows.append(row)
            self._flush()
            return row

    def record(self, row: Row, save: bytes | None = None, **fields: object) -> None:
        with self.lock:
            row.update(fields)
            if save is not None:
                name = f"version-{row['order']}.glb"
                row.update(file=name, kept=True, savedSha256=self._store(name, save))
            self._flush()
            if save is not None:
                atomic(self.folder / "room.glb", save, link=self.folder / name)
                status = {"run": {"unfinished": True, "saved": name}}
                atomic(self.folder / "room.json", json.dumps(status).encode())
