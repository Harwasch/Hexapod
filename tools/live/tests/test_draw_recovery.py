from unittest.mock import AsyncMock, patch

import pytest

from draw import worker


@pytest.mark.asyncio
async def test_recover_before_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORLDLABS_API_KEY", "simulated")
    monkeypatch.setenv("ORGANIZATIONS", "true")
    monkeypatch.setenv("DATA_EXPORT", "true")
    calls = []

    async def cleanup(client: worker.Client) -> None:
        calls.append("cleanup")

    async def unavailable() -> None:
        calls.append("refresh")
        raise LookupError

    with (
        patch.object(worker, "scene_headers", return_value={}),
        patch.object(worker, "recover", cleanup),
        patch.object(worker.Client, "refresh", AsyncMock(side_effect=unavailable)),
        pytest.raises(LookupError),
    ):
        await worker.run("deleted")
    assert calls == ["cleanup", "refresh"]


@pytest.mark.asyncio
@pytest.mark.parametrize("organizations,rights", [(True, True), (False, True), (True, False)])
async def test_deleted_place(
    monkeypatch: pytest.MonkeyPatch, organizations: bool, rights: bool
) -> None:
    from unittest.mock import Mock

    import aiohttp

    monkeypatch.setenv("WORLDLABS_API_KEY", "simulated")
    monkeypatch.setenv("ORGANIZATIONS", str(organizations).lower())
    monkeypatch.setenv("DATA_EXPORT", str(rights).lower())
    missing = aiohttp.ClientResponseError(Mock(), (), status=404)
    with (
        patch.object(worker, "scene_headers", return_value={}),
        patch.object(worker, "recover", AsyncMock()) as cleanup,
        patch.object(worker.Client, "refresh", AsyncMock(side_effect=missing)),
    ):
        if organizations and rights:
            await worker.run("deleted")
            cleanup.assert_awaited_once()
        else:
            with pytest.raises(aiohttp.ClientResponseError):
                await worker.run("deleted")
            cleanup.assert_not_awaited()
