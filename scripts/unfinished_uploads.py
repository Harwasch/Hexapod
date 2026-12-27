"""What has reached storage of each unfinished upload: counts, bytes and times. Read-only.

The Actions log is public and an upload's id opens it, so no key, id or bucket is printed.

Run: python3 scripts/unfinished_uploads.py <bucket>
     (CLOUDFLARE_ACCOUNT_ID, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

SHOWN = 10


def s3api(command: str, *args: str) -> dict[str, Any]:
    endpoint = f"https://{os.environ['CLOUDFLARE_ACCOUNT_ID']}.r2.cloudflarestorage.com"
    done = subprocess.run(
        ["aws", "s3api", command, "--endpoint-url", endpoint, "--region", "auto"]
        + ["--output", "json", *args],
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise SystemExit(f"{command} failed (exit {done.returncode}); output withheld")
    return json.loads(done.stdout or "{}")


def line(started: str, parts: list[dict[str, Any]]) -> str:
    times = sorted(p["LastModified"] for p in parts)
    span = f", parts from {times[0]} to {times[-1]}" if times else ""
    return f"started {started}: {len(parts)} parts, {sum(p['Size'] for p in parts)} bytes{span}"


def main(bucket: str) -> None:
    uploads = s3api("list-multipart-uploads", "--bucket", bucket).get("Uploads", [])
    uploads.sort(key=lambda u: u["Initiated"], reverse=True)
    print(f"{len(uploads)} unfinished uploads, newest first")
    for upload in uploads[:SHOWN]:
        # "=" keeps a value that starts with "-" from being read as an option.
        found = s3api(
            "list-parts",
            f"--bucket={bucket}",
            f"--key={upload['Key']}",
            f"--upload-id={upload['UploadId']}",
        )
        print(line(upload["Initiated"], found.get("Parts", [])))


if __name__ == "__main__":
    main(sys.argv[1])
