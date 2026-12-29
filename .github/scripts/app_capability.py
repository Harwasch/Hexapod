"""Turn on Associated Domains for the app id, once, through the App Store Connect API.

    ASC_KEY_ID=... ASC_ISSUER_ID=... HEX_BUNDLE_ID=... python app_capability.py AuthKey.p8

The archive asks for it (apps/ios/project.yml), and export fails while the app id lacks it.
"""

import json
import os
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

API = "https://api.appstoreconnect.apple.com/v1"
CAPABILITY = "ASSOCIATED_DOMAINS"
Call = Callable[[str, dict[str, Any] | None], dict[str, Any]]


def ensure(call: Call, bundle: str) -> bool:
    """True when it had to be turned on."""
    found = call(f"/bundleIds?filter[identifier]={bundle}&limit=200", None)["data"]
    # The filter also matches ids that only start the same.
    app = next(row["id"] for row in found if row["attributes"]["identifier"] == bundle)
    have = call(f"/bundleIds/{app}/bundleIdCapabilities", None)["data"]
    if any(row["attributes"]["capabilityType"] == CAPABILITY for row in have):
        return False
    data = {
        "type": "bundleIdCapabilities",
        "attributes": {"capabilityType": CAPABILITY},
        "relationships": {"bundleId": {"data": {"type": "bundleIds", "id": app}}},
    }
    call("/bundleIdCapabilities", {"data": data})
    return True


def client(key: Path) -> Call:
    import jwt

    now = int(time.time())
    claims = {"iss": os.environ["ASC_ISSUER_ID"], "iat": now, "exp": now + 600}
    token = jwt.encode(
        claims | {"aud": "appstoreconnect-v1"},
        key.read_text(),
        algorithm="ES256",
        headers={"kid": os.environ["ASC_KEY_ID"]},
    )

    def call(path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        request = urllib.request.Request(
            API + path,
            data=json.dumps(body).encode() if body else None,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return call


if __name__ == "__main__":
    turned_on = ensure(client(Path(sys.argv[1])), os.environ["HEX_BUNDLE_ID"])
    print("Associated Domains turned on" if turned_on else "Associated Domains already on")
