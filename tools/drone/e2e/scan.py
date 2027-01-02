"""Launch a local place, the aircraft and the phone. No navigation lives here."""

import base64
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import av
import cv2
import httpx
import numpy as np
from buildup.geometry import Frame
import position_notice
from preview import K, place_area, place_pose, receipt_for_survey, registered

HERE = Path(__file__).resolve().parent
BINARY = HERE.parents[2] / ".swift-scratch/Sortie/release/Sortie"

cv2.setNumThreads(1)


def load(path):
    return json.loads(path.read_text())


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, allow_nan=False))
    temp.replace(path)


def pose(item):
    return item["position"] + item["rotation"]


def patch(item, rgb):
    mm = np.asarray(item["depth"]).reshape(item["height"], item["width"]) * 1000
    mm = np.where(np.isfinite(mm) & (mm >= 150) & (mm <= 10000), mm, 0)
    if not mm.any():
        return None
    data = Frame(
        "camera", 0, np.array(pose(item["camera"])), np.array(K), mm, rgb
    ).patch()
    return base64.b64encode(data).decode()


def api(method, path, data=None):
    origin = f"http://127.0.0.1:{int(os.environ['DRONE_API_PORT'])}/api/v1"
    r = httpx.request(
        method,
        origin + path,
        json=data,
        headers={"Authorization": "Bearer " + os.environ["API_WRITE_TOKEN"]},
        timeout=10,
        trust_env=False,
    )
    if not r.is_success:
        raise RuntimeError(f"{path} {r.status_code} {r.text[:320]}")
    return r.json() if r.content else None


def spin(site, root):
    uid = str(uuid4())
    grant = api(
        "POST",
        "/scenes/phone",
        {
            "name": site.title() + " · Simulated",
            "scanId": uid,
            "simulated": True,
            "choice": "new",
        },
    )
    path = "/scenes/" + grant["sceneId"]
    sid = grant["identity"].split(":")[1]
    samples = []
    with subprocess.Popen([BINARY, "spin", site], stdout=subprocess.PIPE) as proc:
        for i, line in enumerate(proc.stdout):
            row = json.loads(line)
            rgb = np.frombuffer(base64.b64decode(row["rgb"]), np.uint8).reshape(
                270, 480, 3
            )
            cv2.imwrite(str(root / f"spin-{i:02d}.jpg"), rgb[:, :, ::-1])
            data = patch(row, rgb)
            if not data:
                continue
            camera = pose(row["camera"])
            mm = np.asarray(row["depth"]).reshape(row["height"], row["width"]) * 1000
            points = Frame(
                sid, 500 * i, np.array(camera), np.array(K), mm, rgb
            ).samples()
            samples.append(np.column_stack([points[:, :6], np.full(len(points), i)]))
            # Keyframes for the browser. Keep the full spin for tracking.
            if i % 2:
                continue
            camera = place_pose(camera, row["origin"])
            element = {
                "id": f"kf:{sid}:{i}",
                "class": "keyframe",
                "layer": "photo",
                "pose": camera,
                "bounds": [v - 5 for v in camera[:3]] + [v + 5 for v in camera[:3]],
                "provenance": "observed",
                "evidenceRefs": [sid, uid],
                "deviceMs": 500 * i,
            }
            api(
                "POST",
                path + "/versions",
                {
                    "op": "upsert",
                    "element": element,
                    "previewBase64": data,
                    "expectedVersion": 0,
                },
            )
    if proc.returncode:
        raise RuntimeError("Spin failed")
    np.save(root / "spin.npy", np.vstack(samples).astype("float32"))
    api("POST", "/scenes/phone/" + uid + "/stop")
    return path, uid, sid, row["origin"]


def prepare(site, root):
    path, spin_id, phone, origin = spin(site, root)
    scan_id = str(uuid4())
    start = {
        "scanId": scan_id,
        "spinScanId": spin_id,
        "name": "Neo 2",
        "simulated": True,
    }
    sensor = api("POST", path + "/drone", start)["sensorId"]
    # The spin recorder is now unplugged. Retire its live sensor, retaining
    # its registered visit and keyframes. The remaining camera uses HTTPS.
    api("DELETE", path + "/sensors/" + phone)
    sentence = (
        "Do the west half of the parcel"
        if site == "home"
        else "Cover the south side of the property"
    )
    request = json.loads(
        subprocess.check_output([BINARY, "plan", site, scan_id, sentence])
    )
    proposal = api("POST", path + "/mission", request)
    assert proposal["scan"] and not proposal.get("question")
    config = {
        "site": site,
        "origin": origin,
        "path": path,
        "sensor": sensor,
        "start": start,
        "request": request,
        "proposal": proposal,
    }
    save(root / "place.json", config)
    return config


def images(directory):
    # A complete IDR is saved before its first byte leaves the aircraft.
    import hashlib

    for file in sorted(directory.glob("*.hevc")):
        yield hashlib.sha256(file.read_bytes()).hexdigest(), file


def picture(file):
    codec = av.CodecContext.create("hevc", "r")
    codec.thread_count = 1
    (frame,) = codec.decode(av.Packet(file.read_bytes()))
    return frame.to_ndarray(format="rgb24")


def version(directory, item, sensor, leg, seq, cloud):
    t = item["telemetry"]
    if item.get("bound") is None:
        return None
    rgb = picture(dict(images(directory))[item["id"]])
    data = patch(item, rgb) if item.get("depth") else None
    if not data:
        observed = registered(pose(item["camera"]), cloud)
        data = patch(
            {"camera": item["camera"], "width": 96, "height": 54, "depth": observed},
            rgb,
        )
    if not data:
        return None
    return {
        "sensorId": sensor,
        "sequence": seq,
        "leg": leg,
        "body": pose(item["body"]),
        "camera": pose(item["camera"]),
        "deviceMs": int(item["time"] * 1000),
        "capturedMs": round((time.time() + item["time"] - time.monotonic()) * 1000),
        "batteryPercent": t["batteryPercent"],
        "flight": t["flight"],
        "tracking": "locked",
        "previewBase64": data,
    }


def board(directory, sample, leg, seq):
    mission = load(directory / "confirmed.json")
    areas = {
        k: [v["proposal"] for v in mission[k]] for k in ("scan", "mayFly", "avoid")
    }
    q = sample["question"]
    found = q["target"]["area"]
    deadline = datetime.now(UTC) + timedelta(
        seconds=29 + q["askedAt"] - time.monotonic()
    )
    return dict(
        **areas,
        done=[],
        sequence=seq,
        leg=leg,
        found=[found],
        question={
            "id": q["id"],
            "target": found["id"],
            "batteryPercent": q["target"]["batteryPercent"],
            "expiresAt": deadline.isoformat(),
        },
    )


def publish(directory, config, phone, leg, mode):
    cloud = np.load(directory.parent / "spin.npy")[:, :3]
    seq = leg * 1000 + 1
    next_send = next_answer = 0
    last = None
    asked = paused = False
    original = None
    path = config["path"]
    url = path + "/mission/" + config["start"]["scanId"]
    limit = time.monotonic() + 85
    while phone.poll() is None and time.monotonic() < limit:
        time.sleep(0.04)
        if not paused and (directory / "suspend").exists():
            paused = True
            phone.send_signal(signal.SIGSTOP)
            try:
                time.sleep(3.6)
            finally:
                phone.send_signal(signal.SIGCONT)
        if (directory / "advice.json").exists() and not (
            directory / "reply.json"
        ).exists():
            request = load(directory / "advice.json")
            reply = api("POST", path + "/mission", request)
            if mode == "hostile":
                (directory / "hostile").touch()
                reply = {
                    "action": "ask",
                    "ids": ["outside"],
                    "outline": [[900, 900], [901, 900], [901, 901]],
                }
            save(directory / "reply.json", reply)
        if (
            original is not None
            and mode == "web"
            and time.monotonic() >= next_answer
            and not (directory / "answer.json").exists()
        ):
            next_answer = time.monotonic() + 0.25
            answer = api("GET", url).get("answer")
            if answer:
                save(
                    directory / "answer.json",
                    receipt_for_survey(answer, original, config["origin"]),
                )
        if time.monotonic() < next_send:
            continue
        frames = sorted(directory.glob("[0-9]*.json"))
        if not frames or last == frames[-1]:
            continue
        last = frames[-1]
        item = load(last)
        if (
            time.monotonic() - item["time"] >= 3
            or item["telemetry"]["flight"] != "flying"
        ):
            continue
        # Reserve the first rate-limited picture for the question on screen.
        if mode in ("phone", "web", "late") and not asked and not item.get("question"):
            continue
        data = version(directory, item, config["sensor"], leg, seq, cloud)
        if data:
            for key in ("body", "camera"):
                data[key] = place_pose(data[key], config["origin"])
            api("POST", path + "/drone/versions", data)
            with (directory / "published.jsonl").open("a") as f:
                print(
                    json.dumps(
                        {"id": item["id"], "time": item["time"], "sequence": seq}
                    ),
                    file=f,
                )
            next_send = time.monotonic() + 1
            if item.get("question") and not asked and mode in ("phone", "web", "late"):
                payload = board(directory, item, leg, seq)
                original = payload["found"][0]
                for key in ("scan", "mayFly", "avoid", "found"):
                    payload[key] = [
                        place_area(a, config["origin"]) for a in payload[key]
                    ]
                api("PUT", url, payload)
                asked = True
                q = payload["question"]
                answer = {
                    "leg": leg,
                    "questionId": q["id"],
                    "choice": "scan",
                    "shown": payload["found"][0],
                }
                if mode == "phone":
                    receipt = api("POST", url + "/answer", answer)
                    assert receipt["won"]
                    save(
                        directory / "answer.json",
                        receipt_for_survey(
                            receipt["answer"], original, config["origin"]
                        ),
                    )
                save(directory / "board.json", payload)
            seq += 1
    if phone.poll() is None:
        raise TimeoutError("Phone")
    return seq - leg * 1000 - 1


def flight(root, config, leg, mode, seconds):
    directory = root / str(leg)
    directory.mkdir()
    save(directory / "proposal.json", config["proposal"])
    if leg:
        assert (
            api("POST", config["path"] + "/drone", config["start"])["sensorId"]
            == config["sensor"]
        )
        previous = root / str(leg - 1)
        save(
            directory / "previous.json",
            load(
                previous
                / (
                    "answered.json"
                    if (previous / "answered.json").exists()
                    else "confirmed.json"
                )
            ),
        )
        (directory / "resume").write_bytes(
            (root / str(leg - 1) / "checkpoint").read_bytes()
        )
    site = config["site"]
    peer = HERE / "peer.py"
    with (directory / "peer.log").open("w") as log:
        aircraft = subprocess.Popen(
            [sys.executable, peer, BINARY, site, directory, mode],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        with (directory / "phone.log").open("w") as log:
            phone = subprocess.Popen(
                [
                    "stdbuf",
                    "-oL",
                    BINARY,
                    "phone",
                    site,
                    directory,
                    str(seconds),
                    sys.executable,
                    peer,
                    config["start"]["scanId"],
                    str(leg),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        try:
            sent = publish(directory, config, phone, leg, mode)
        except Exception:
            # An HTTP failure cannot end flight. Give the guard and the
            # aircraft their independent watchdog intervals, then fail the run.
            phone.wait(timeout=55)
            raise
        finally:
            if phone.poll() is None:
                phone.terminate()
            phone.wait(timeout=5)
    finally:
        if aircraft.poll() is None:
            aircraft.terminate()
        aircraft.wait(timeout=5)
    print((directory / "phone.log").read_text()[:1400], flush=True)
    print((directory / "peer.log").read_text()[:500], flush=True)
    return sent, phone.returncode


def paused_during_flight(timeline):
    paused = [t for t in timeline if t["fault"] == "suspend"]
    return (
        paused
        and paused[0]["flight"] == "flying"
        and paused[-1]["time"] - paused[0]["time"] >= 3
        and all(
            not any(t["command"]["sticks"].values())
            for t in paused
            if 0.5 < t["time"] - paused[0]["time"] < 3
        )
    )


def run(root, site, mode):
    from score import load_run, score
    from transfer import record, upload

    root.mkdir()
    config = prepare(site, root)
    print(config["path"], flush=True)
    watcher = None
    if mode == "film":
        with (root / "web.log").open("w") as log:
            watcher = subprocess.Popen(
                [
                    "taskset",
                    "-c",
                    str(max(os.sched_getaffinity(0))),
                    "node",
                    HERE / "watch.mjs",
                    root,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    try:
        if watcher:
            deadline = time.monotonic() + 45
            while not (root / "web/ready").exists():
                if watcher.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError((root / "web.log").read_text()[-1200:])
                time.sleep(0.1)
        modes = ["phone", "web"] if watcher else ["phone"] if mode == "fast" else [mode]
        results = []
        for leg, answer in enumerate(modes):
            sent, status = flight(root, config, leg, answer, 9 if watcher else 6)
            directory = root / str(leg)
            timeline, samples = load_run(directory)
            row = score(timeline, samples)
            row.update(
                positionWarning=position_notice.WARNING,
                sent=sent,
                status=status,
                answered=(directory / "answered.json").exists(),
            )
            results.append(row)
            save(root / "metrics.json", results)
            print(row, flush=True)
            if row["contact"] or not row["landed"] or not row["launched"]:
                raise RuntimeError("Unsafe or incomplete flight")
            if answer == "loss":
                assert (
                    row["fault"] == "loss"
                    and row["landed"]
                    and not (directory / "checkpoint").exists()
                )
            else:
                if status or not (directory / "checkpoint").exists():
                    raise RuntimeError("No confirmed touchdown")
            if mode in ("loss", "vehicle", "suspend", "reserve"):
                assert row["fault"] == mode
                if mode == "vehicle":
                    entered = next(t for t in timeline if t["command"]["vehicle"])
                    # Downward protection holds for the vehicle's full transit.
                    assert timeline[-1]["time"] - entered["time"] > 3
                    assert "Override 0x1F" not in (directory / "peer.log").read_text()
                    assert all(
                        t["flight"] == "landing"
                        for t in timeline
                        if 0 <= t["time"] - entered["time"] < 3
                    )
                if mode == "suspend":
                    assert paused_during_flight(timeline)
                if mode == "reserve":
                    assert row["decisions"].get("battery")
                return
            if mode == "hostile":
                assert (directory / "reply.json").exists() and not row["answered"]
                assert load(directory / "confirmed.json") == load(
                    directory / "unchanged.json"
                )
                return
            if mode == "late":
                # Wait for the last published picture to expire on the server.
                time.sleep(3.1)
                payload = load(directory / "board.json")
                q = payload["question"]
                url = (
                    config["path"] + "/mission/" + config["start"]["scanId"] + "/answer"
                )
                try:
                    api(
                        "POST",
                        url,
                        {
                            "questionId": q["id"],
                            "leg": leg,
                            "choice": "scan",
                            "shown": payload["found"][0],
                        },
                    )
                except RuntimeError as error:
                    assert "409" in str(error)
                else:
                    raise RuntimeError("Late reply accepted")
                assert not row["answered"]
                return
        clips = [
            clip
            for leg in range(len(modes))
            for clip in record(BINARY, site, root / str(leg), leg, K, config["origin"])
        ]
        if not clips:
            raise RuntimeError("No matched recording")
        result = upload(api, root, config, clips)
        save(root / "finished.json", result)
        print(result, flush=True)
        if watcher:
            assert watcher.wait(timeout=30) == 0
            assert load(root / "web/result.json")["answered"]
            assert load(root / "web/result.json")["shots"] > 0
            print(load(root / "web/result.json"))
        if not all(row["sent"] and row["answered"] for row in results):
            raise RuntimeError("Missing preview or answer")
    finally:
        if watcher and watcher.poll() is None:
            watcher.terminate()
            watcher.wait(timeout=5)


if __name__ == "__main__":
    run(
        Path(sys.argv[1]).resolve(),
        sys.argv[2],
        sys.argv[3] if len(sys.argv) > 3 else "fast",
    )
