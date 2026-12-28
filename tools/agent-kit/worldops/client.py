"""Place-key MCP and run calls. Storage requests never inherit API headers."""

import json
import os
import re
import sys
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

type Row = dict[str, Any]


class KitError(Exception):
    """Only messages safe to display, never raw exception text."""


class Refused(KitError):
    pass


def checked_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.hostname or parts.username is not None or parts.fragment:
        raise KitError("Invalid URL")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}
    ):
        raise KitError("HTTPS required outside localhost")
    return url


def success(response: httpx.Response) -> None:
    if not response.is_success:
        raise KitError(f"HTTP {response.status_code}")


class Place:
    def __init__(self, http: httpx.Client, verbose: bool):
        self.http = http
        self.verbose = verbose
        self.key = os.getenv("WORLDOPS_PLACE_KEY", "")
        url = os.getenv("WORLDOPS_URL", "").rstrip("/")
        if not self.key or not url:
            raise KitError("Set WORLDOPS_URL and WORLDOPS_PLACE_KEY")
        if urlsplit(url).query:
            raise KitError("Invalid WORLDOPS_URL")
        self.base = checked_url(url).removesuffix("/mcp").removesuffix("/api/v1") + "/api/v1"
        self.serial = 0

    def _request(self, path: str, data: Row | None = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.key}"}
        if path == "/mcp":
            headers.update(
                {
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2025-06-18",
                }
            )
        if data is None:
            response = self.http.get(self.base + path, headers=headers)
        else:
            body = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
            if len(body) > 6 * 1024 * 1024:
                raise KitError("Request exceeds 6 MiB")
            if self.key.encode() in body:
                raise KitError("Request contains the place key")
            headers["Content-Type"] = "application/json"
            response = self.http.post(self.base + path, headers=headers, content=body)
        if path.startswith("/agent/run"):
            if response.status_code == 401:
                raise KitError("stop")
            if response.status_code == 404:
                raise KitError("no_run")
        success(response)
        return response

    def status(self) -> Row:
        run: Row = self._request("/agent/run").json()
        return run

    def save_url(self, size: int) -> str:
        signed = self._request("/agent/run/save", {"sizeBytes": size}).json()
        return checked_url(signed["url"])

    def beat(self, state: Literal["running", "paused"], reason: str | None = None) -> Row:
        """The host supplies its state. Reading status must never resume a paused run."""
        data: Row = {"state": state}
        if reason is not None:
            data["reason"] = reason
        reply: Row = self._request("/agent/run/beat", data).json()
        if type(reply.get("stop")) is not bool:
            raise KitError("Invalid heartbeat response")
        return reply

    def call(self, name: str, **arguments: Any) -> Row:
        self.serial += 1
        if self.verbose:
            print(f"MCP {name}", file=sys.stderr)
        response = self._request(
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": self.serial,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            # The server emits one JSON line per event, with comments between events.
            for line in response.iter_lines():
                if line.startswith("data:"):
                    envelope = json.loads(line[5:])
                    if "id" in envelope:
                        break
            else:
                raise KitError("No judgement received. Check feedback before retrying.")
        else:
            envelope = response.json()
        if envelope.get("id") != self.serial or "error" in envelope:
            raise KitError("Invalid MCP reply")
        result = envelope["result"]
        if result.get("isError"):
            code = json.loads(result["content"][0]["text"])["error"]["code"]
            raise Refused(code if re.fullmatch("[a-z_]{1,48}", code) else "refused")
        answer: Row = result["structuredContent"]
        if name == "get_frame" and "X-Keyframe-SHA256" in response.headers:
            answer["X-Keyframe-SHA256"] = response.headers["X-Keyframe-SHA256"]
        return answer
