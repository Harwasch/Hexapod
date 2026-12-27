"""The tools send the API's key to the API, and never to the bucket a file redirects to."""

import urllib.request

import pytest

import attach_sidecars
import fetch_capture


@pytest.mark.parametrize("signed", [attach_sidecars._signed, fetch_capture._signed])
def test_the_key_goes_to_the_api_only(signed, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_WRITE_TOKEN", "key")
    ours = signed(urllib.request.Request("https://api.invalid/api/v1/captures/x/splat.ply"))
    assert ours.get_header("Authorization") == "Bearer key"
    assert "Authorization" not in ours.headers  # what urllib copies onto a redirect
    bucket = signed(urllib.request.Request("https://bucket.invalid/tiles/tileset.json"))
    assert bucket.get_header("Authorization") is None
    monkeypatch.delenv("API_WRITE_TOKEN")
    bare = signed(urllib.request.Request("https://api.invalid/api/v1/sites"))
    assert bare.get_header("Authorization") is None
