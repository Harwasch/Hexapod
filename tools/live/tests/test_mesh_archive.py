import aiohttp
import pytest

from buildup.mesh import MeshArchive
from protocol import Packet


def chunk(anchor: int, x: float, kind: str = "add") -> bytes:
    p = Packet(kind, 100)
    p.anchor = anchor
    p.color = 0
    p.values = (x, 0, 0, x + 1, 0, 0, x, 1, 0)
    p.indices = (0, 1, 2)
    return p.encode()


class FakeWriter:
    def __init__(self) -> None:
        self.writes: list[tuple[str, int, bytes]] = []
        self.removed: list[str] = []
        self.stored: dict[str, int] = {}
        self.fail_once = False

    async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
        if self.fail_once:
            self.fail_once = False
            raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        current = self.stored.get(element["id"], 0)
        if current != expected:
            raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        self.stored[element["id"]] = current + 10
        self.writes.append((element["id"], expected, blob))
        return current + 10

    async def remove(self, key: str) -> int:
        self.removed.append(key)
        self.stored.pop(key, None)
        return 1

    async def elements(self) -> list[dict]:
        return [{"id": k, "version": v} for k, v in self.stored.items()]


@pytest.mark.asyncio
async def test_chunks_are_coalesced_versioned_and_removed() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 0))
    archive.offer("phone", chunk(7, 5, "update"))  # newest bytes win
    archive.offer("phone", chunk(8, 0))
    await archive.flush()
    assert [(key, expected) for key, expected, _ in writer.writes] == [
        ("mesh:phone:7", 0),
        ("mesh:phone:8", 0),
    ]
    assert writer.writes[0][2] == chunk(7, 5, "update")
    archive.offer("phone", chunk(7, 9, "update"))
    await archive.flush()
    assert writer.writes[-1][:2] == ("mesh:phone:7", 10)
    remove = Packet("remove", 200)
    remove.anchor = 8
    archive.offer("phone", remove.encode())
    await archive.flush()
    assert writer.removed == ["mesh:phone:8"]


@pytest.mark.asyncio
async def test_a_restarted_worker_learns_existing_versions() -> None:
    writer = FakeWriter()
    writer.stored["mesh:phone:7"] = 40
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 1))
    await archive.flush()  # 409, learns version 40, keeps the chunk pending
    await archive.flush()
    assert writer.writes == [("mesh:phone:7", 40, chunk(7, 1))]


def test_element_has_both_clocks() -> None:
    from buildup.mesh import element

    packet = Packet.decode(chunk(3, 2))
    row = element("phone", packet, 555)
    assert row["deviceMs"] == 100 and row["receivedMs"] == 555
    assert row["bounds"] == [2, 0, 0, 3, 1, 0]


@pytest.mark.asyncio
async def test_first_packet_after_restart_can_remove_a_persisted_anchor() -> None:
    writer = FakeWriter()
    writer.stored["mesh:phone:7"] = 40
    archive = MeshArchive(writer)
    remove = Packet("remove", 200)
    remove.anchor = 7
    archive.offer("phone", remove.encode())
    await archive.flush()
    assert not writer.stored
