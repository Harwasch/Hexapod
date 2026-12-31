"""Observe both SDK transports including their preflight requests."""

import asyncio

import httpx2
import pytest
from test_loop import Fakes
from test_loop import clock as clock


@pytest.mark.parametrize("choice", [True, False, None])
def test_openai_choice(choice: bool | None) -> None:
    class Run(Fakes):
        def api(self, req: httpx2.Request) -> httpx2.Response:
            response = super().api(req)
            if req.url.path.endswith("/claim"):
                assert req.headers["x-provider-checks"] == "1"
                return httpx2.Response(
                    200, json=response.json(), headers={"x-provider-checks": "1"}
                )
            if req.url.path.endswith("/beat") and choice is not None:
                return httpx2.Response(
                    200, json=response.json(), headers={"x-openai-allowed": "1" if choice else "0"}
                )
            return response

        async def provider(self, req: httpx2.Request) -> httpx2.Response:
            hosts.append(req.url.host)
            return await super().provider(req)

    hosts: list[str] = []
    run = Run()
    assert asyncio.run(run.start()) is None
    assert "claude.test" in hosts
    assert ("openai.test" in hosts) == (choice is True)
    assert ("reserve openai" in run.events) == (choice is True)


@pytest.mark.parametrize("interrupted", [False, True])
def test_withdraw_at_preflight(interrupted: bool) -> None:
    class Run(Fakes):
        def api(self, req: httpx2.Request) -> httpx2.Response:
            response = super().api(req)
            if req.url.path.endswith("/claim"):
                response.headers["x-provider-checks"] = "1"
            if req.url.path.endswith("/beat"):
                response.headers["x-openai-allowed"] = "0" if requests else "1"
            return response

        async def provider(self, req: httpx2.Request) -> httpx2.Response:
            if req.url.host == "openai.test":
                requests.append(req.url.path)
                if interrupted and len(requests) == 1:
                    return httpx2.Response(503, json={"error": "busy"})
            return await super().provider(req)

    requests: list[str] = []
    run = Run()
    assert asyncio.run(run.start()) is None
    assert len(requests) == 1 and requests[0].endswith("/input_tokens")
    assert "reserve openai" not in run.events


def test_loopback_only() -> None:
    import sys

    sys.audit("socket.connect", None, ("127.0.0.1", 1))
    with pytest.raises(OSError, match="loopback"):
        sys.audit("socket.connect", None, ("192.0.2.1", 1))
    with pytest.raises(OSError, match="loopback"):
        sys.audit("socket.getaddrinfo", "example.com", 443)


def test_withdraw_after_reservation() -> None:
    class Run(Fakes):
        def api(self, req: httpx2.Request) -> httpx2.Response:
            response = super().api(req)
            if req.url.path.endswith("/claim"):
                response.headers["x-provider-checks"] = "1"
            if req.url.path.endswith("/beat"):
                reserved = "reserve openai" in self.events
                response.headers["x-openai-allowed"] = "0" if reserved else "1"
            return response

    run = Run()
    assert asyncio.run(run.start()) is None
    assert "reserve openai" in run.events
    assert len(run.sent) + 1 == len(run.counted)
