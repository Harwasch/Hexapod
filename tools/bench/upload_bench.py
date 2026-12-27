"""Upload throughput and resume through the API's multipart endpoints, all on this machine.

    apps/api/.venv/bin/python tools/bench/upload_bench.py <pg port> <api port> <s3 port> \
        <work dir> <out.json> [--mb 100] [--repeat 5]

No docker and no cloud. Three local processes:

* a throwaway PostGIS database (the caller's server on `<pg port>`; this script creates
  and migrates `twin_upload_bench`);
* the real API (`uvicorn app.main:app`), with `S3Storage` pointed at
* moto's S3 server (`moto.server.ThreadedMotoServer`), standing in for R2.

The client is the web uploader's walk (`apps/web/src/api/uploads.ts`
`uploadCaptureFile`), in Python: register the file, PUT each presigned part in order on
one connection (as uploads.ts and the phone's `BundleUploader`, `httpMaximumConnectionsPerHost
= 1`, both do), presign the next window, complete. Resume is the same function given
`{fileId, parts}`: one presign from `parts + 1`, then the remaining parts.

Measures, for a `--mb` MB file of random bytes:

* `throughputMBps`: the median of `--repeat` uninterrupted uploads, register to complete;
* resume: a second upload stopped after the part that crosses 50 %, then resumed by a
  fresh client from the parts it kept; reports the bytes sent again (should be 0), the
  time from resume to the first new part stored, and checks the stored object's SHA-256.

Loopback has no network cost, so the MB/s is the client + API + storage overhead ceiling,
not a phone on Wi-Fi.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import boto3
import httpx
from moto.server import ThreadedMotoServer

API = Path(__file__).resolve().parents[2] / "apps" / "api"
BUCKET = "upload-bench"


class Stop(Exception):
    pass


def upload(
    client: httpx.Client,
    storage: httpx.Client,
    capture: str,
    data: bytes,
    *,
    resume: dict | None = None,
    stop_after: int | None = None,
    log: list[dict] | None = None,
) -> dict:
    parts = list(resume["parts"]) if resume else []
    file_id = resume["fileId"] if resume else None
    if file_id is None:
        reply = client.post(
            f"/api/v1/captures/{capture}/files",
            json={
                "filename": "capture.bin",
                "contentType": "application/octet-stream",
                "bytes": len(data),
            },
        )
        reply.raise_for_status()
        body = reply.json()
        file_id, window = body["file"]["id"], body["upload"]
    else:
        window = presign(client, capture, file_id, len(parts) + 1)
    sent = 0
    while True:
        for part in window["parts"]:
            n = part["partNumber"]
            if any(p["partNumber"] == n for p in parts):
                continue
            start = (n - 1) * window["partSize"]
            blob = data[start : start + window["partSize"]]
            put = storage.put(part["url"], content=blob)
            put.raise_for_status()
            parts.append({"partNumber": n, "etag": put.headers["etag"]})
            sent += len(blob)
            if log is not None:
                log.append({"part": n, "at": time.monotonic(), "bytes": len(blob)})
            if stop_after is not None and start + len(blob) >= stop_after:
                raise Stop(json.dumps({"fileId": file_id, "parts": parts, "sent": sent}))
        if window["nextPartNumber"] is None:
            break
        window = presign(client, capture, file_id, window["nextPartNumber"])
        if not window["parts"]:
            break
    done = client.post(
        f"/api/v1/captures/{capture}/files/{file_id}/complete",
        json={"parts": sorted(parts, key=lambda p: p["partNumber"])},
    )
    done.raise_for_status()
    return {"file": done.json(), "sent": sent, "partSize": window["partSize"]}


def presign(client: httpx.Client, capture: str, file_id: str, first: int) -> dict:
    reply = client.post(
        f"/api/v1/captures/{capture}/files/{file_id}/parts", json={"firstPartNumber": first}
    )
    reply.raise_for_status()
    return reply.json()


def new_capture(client: httpx.Client, name: str) -> str:
    reply = client.post("/api/v1/captures", json={"name": name, "kind": "video"})
    reply.raise_for_status()
    return reply.json()["id"]


def stored_sha(s3, file: dict) -> str:
    key = file.get("storageKey") or file.get("key")
    if not key:
        listed = s3.list_objects_v2(Bucket=BUCKET)["Contents"]
        key = max(listed, key=lambda o: o["LastModified"])["Key"]
    body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
    return hashlib.sha256(body).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pg_port", type=int)
    parser.add_argument("api_port", type=int)
    parser.add_argument("s3_port", type=int)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--mb", type=int, default=100)
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)

    moto = ThreadedMotoServer(ip_address="127.0.0.1", port=args.s3_port, verbose=False)
    moto.start()
    endpoint = f"http://127.0.0.1:{args.s3_port}"
    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id="bench",
        aws_secret_access_key="bench",
        region_name="us-east-1",
    )
    s3.create_bucket(Bucket=BUCKET)

    db = "twin_upload_bench"
    url = f"postgresql+psycopg://postgres@127.0.0.1:{args.pg_port}/{db}"
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith(("OBJECT_STORAGE_", "API_"))},
        "DATABASE_URL": url,
        "APP_ENV": "development",
        "OBJECT_STORAGE_ENDPOINT_URL": endpoint,
        "OBJECT_STORAGE_BUCKET": BUCKET,
        "OBJECT_STORAGE_ACCESS_KEY": "bench",
        "OBJECT_STORAGE_SECRET_KEY": "bench",
        "OBJECT_STORAGE_REGION": "us-east-1",
        "PHONE_UPLOAD_AUTO_PROCESS": "false",
    }
    python = sys.executable
    subprocess.run(
        [
            python,
            "-c",
            (
                "import sqlalchemy as s;e=s.create_engine("
                + repr(url.rsplit("/", 1)[0] + "/postgres")
                + ",isolation_level='AUTOCOMMIT');c=e.connect();"
                f"c.exec_driver_sql('DROP DATABASE IF EXISTS {db}');c.exec_driver_sql('CREATE DATABASE {db}')"
            ),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [python, "-m", "alembic", "upgrade", "head"],
        cwd=API,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=(args.work / "alembic.log").open("w"),
    )
    server = subprocess.Popen(
        [
            python,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(args.api_port),
            "--log-level",
            "warning",
        ],
        cwd=API,
        env=env,
        stdout=(args.work / "api.log").open("w"),
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{args.api_port}"
    try:
        for _ in range(150):
            try:
                if httpx.get(base + "/api/v1/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        data = os.urandom(args.mb * 1_000_000)
        sha = hashlib.sha256(data).hexdigest()
        with (
            httpx.Client(base_url=base, timeout=120) as client,
            httpx.Client(timeout=120) as storage,
        ):
            times, whole_ok = [], True
            for n in range(args.repeat):
                capture = new_capture(client, f"upload bench {n}")
                began = time.monotonic()
                whole = upload(client, storage, capture, data)
                times.append(time.monotonic() - began)
                whole_ok = whole_ok and stored_sha(s3, whole["file"]) == sha
            whole_s = statistics.median(times)

            capture = new_capture(client, "upload bench resume")
            began = time.monotonic()
            try:
                upload(client, storage, capture, data, stop_after=len(data) // 2)
                raise SystemExit("the interrupted upload finished")
            except Stop as stop:
                kept = json.loads(str(stop))
            first_s = time.monotonic() - began
        # A new client and connection pool, as after an app restart.
        with (
            httpx.Client(base_url=base, timeout=120) as client,
            httpx.Client(timeout=120) as storage,
        ):
            log: list[dict] = []
            began = time.monotonic()
            resumed = upload(client, storage, capture, data, resume=kept, log=log)
            resume_s = time.monotonic() - began
            resumed_ok = stored_sha(s3, resumed["file"]) == sha
        result = {
            "method": (
                "tools/bench/upload_bench.py: real API multipart endpoints (uvicorn, local PostGIS)"
                " with S3Storage on moto's S3 server, loopback; web uploader walk (uploads.ts) in"
                " Python, one connection, parts in order"
            ),
            "fileMB": args.mb,
            "partSizeBytes": whole["partSize"],
            "parts": len(kept["parts"]) + len(log),
            "throughputMBps": round(args.mb / whole_s, 1),
            "uploadS": round(whole_s, 2),
            "runs": args.repeat,
            "throughputRangeMBps": [round(args.mb / max(times), 1), round(args.mb / min(times), 1)],
            "intactAfterUpload": whole_ok,
            "resume": {
                "interruptedAtPercent": round(100 * kept["sent"] / len(data), 1),
                "partsKept": len(kept["parts"]),
                "firstLegS": round(first_s, 2),
                "resumeLegS": round(resume_s, 2),
                "resumeToFirstNewPartMs": round(1000 * (log[0]["at"] - began), 1) if log else None,
                "bytesResent": resumed["sent"] + kept["sent"] - len(data),
                "intactAfterResume": resumed_ok,
            },
        }
        args.out.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result))
    finally:
        server.terminate()
        server.wait(10)
        moto.stop()


if __name__ == "__main__":
    main()
