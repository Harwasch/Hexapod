"""Plays the video of a drone request marked TEST, through the Requests page's own link.

    API_WRITE_TOKEN=... python3 scripts/request_video_check.py <api>

The log is public: no name, address, id or link is printed, and only requests whose name
starts with TEST are opened, never a visitor's. Needs ffprobe.
"""

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request


def tests(rows):
    """The TEST requests that have a video, newest first."""
    return [r for r in rows if r["name"].upper().startswith("TEST") and r.get("videoUrl")]


def refused(url):
    """Whether the file stays shut without the link's signature."""
    try:
        with urllib.request.urlopen(url.split("?")[0], timeout=30):
            return False
    except urllib.error.HTTPError as error:
        return error.code in (400, 401, 403, 404)


def main():
    request = urllib.request.Request(
        sys.argv[1].rstrip("/") + "/api/v1/scan-requests?limit=50",
        headers={"Authorization": "Bearer " + os.environ["API_WRITE_TOKEN"]},
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        found = tests(json.load(answer))
    if not found:
        print("FAIL no TEST request has a video")
        return 1
    url = found[0]["videoUrl"]
    with tempfile.NamedTemporaryFile() as file:
        with urllib.request.urlopen(url, timeout=60) as answer:
            kind = answer.headers.get("Content-Type")
            file.write(answer.read())
        file.flush()
        run = ["-v", "error", "-select_streams", "v:0", "-count_frames"]
        show = ["-show_entries", "stream=codec_name,width,height,nb_read_frames", "-of", "json"]
        probe = subprocess.run(
            ["ffprobe", *run, *show, file.name], capture_output=True, text=True, check=False
        )
        streams = json.loads(probe.stdout or "{}").get("streams") or [{}]
        size = os.path.getsize(file.name)
    frames = int(streams[0].get("nb_read_frames") or 0)
    checks = [
        (frames > 0, f"the video plays: {streams[0].get('codec_name')}, {frames} frames"),
        ((kind or "").startswith("video/"), f"sent as {kind}, {size} bytes"),
        (refused(url), "without its link the file is refused"),
    ]
    for ok, text in checks:
        print("PASS" if ok else "FAIL", text)
    return 0 if all(ok for ok, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
