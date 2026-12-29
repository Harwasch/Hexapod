"""Write the file that lets the iPhone app open the website's scan links.

    APPLE_TEAM_ID=... python3 .github/scripts/app_links.py apps/web/dist

Only a /scan link with the app's code in it (`#<place>/<key>/<code>`) goes to the app. A plain
/scan stays in the browser, where a visitor scans with no app.
"""

import json
import os
import sys
from pathlib import Path

BUNDLE_ID = "com.harwasch.hex"
PLACE = ".well-known/apple-app-site-association"


def association(team: str) -> dict[str, object]:
    components = [{"/": "/scan", "#": "*/wo_pk_*/*"}]
    return {
        "applinks": {"details": [{"appIDs": [f"{team}.{BUNDLE_ID}"], "components": components}]}
    }


def main() -> None:
    team = os.environ.get("APPLE_TEAM_ID", "").strip()
    if not team:
        print("::warning::no APPLE_TEAM_ID: scan links open in the browser, never in the app")
        return
    path = Path(sys.argv[1]) / PLACE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(association(team)))


if __name__ == "__main__":
    main()
