"""The Office dump as a folder the agent's read-only replay reads (stdlib only).

    python3 tools/bench/office_dir.py <office.jsonl.gz> <out dir>

Writes `<out>/snapshot` (scene, sensors, head elements; the same head rule and camelCase
keys as apps/web/e2e/officeFixture.ts) and `<out>/previews/<version>` (each stored
preview's bytes: the live keyframes' T2KF patches among them). Also writes
`<out>/timeline.json`: when the scan started and when the first element of each agent
layer was committed, from the dump's `scene_versions` and `scene_elements` rows.
"""

import base64
import gzip
import json
import sys
from datetime import datetime
from pathlib import Path

CAMEL = {
    "class_name": "class",
    "evidence_refs": "evidenceRefs",
    "device_ms": "deviceMs",
    "received_ms": "receivedMs",
}


def blob(content) -> bytes:
    if isinstance(content, str):
        return bytes.fromhex(content.removeprefix("\\x"))
    return base64.b64decode(content["$b64"])


def main() -> None:
    dump, out = Path(sys.argv[1]), Path(sys.argv[2])
    rows: dict[str, list[dict]] = {}
    with gzip.open(dump, "rt") as lines:
        for line in lines:
            if line.strip():
                item = json.loads(line)
                if item.get("row"):
                    rows.setdefault(item["table"], []).append(item["row"])
    last: dict[str, tuple[int, str]] = {}
    for r in rows.get("scene_versions", []):
        eid = r.get("element_id")
        if eid and last.get(eid, (0, ""))[0] < r["version"]:
            last[eid] = (r["version"], r["op"])
    elements = []
    for r in rows.get("scene_elements", []):
        if last.get(r["id"]) != (r["version"], "upsert"):
            continue
        data = {CAMEL.get(k, k): v for k, v in r["data"].items()}
        elements.append(
            {**data, "version": r["version"], "createdAt": r["created_at"], "supersededAt": None}
        )
    sensors = [
        {"id": s["id"], "name": s["name"], "kind": s["kind"], "simulated": s["simulated"]}
        for s in rows.get("scene_sensors", [])
    ]
    scene = rows["scenes"][0]
    (out / "previews").mkdir(parents=True, exist_ok=True)
    for r in rows.get("scene_previews", []):
        (out / "previews" / str(r["version"])).write_bytes(blob(r["content"]))
    snapshot = {
        "scene": {"id": scene["id"], "name": scene["name"], "version": scene["version"]},
        "sensors": sensors,
        "elements": elements,
        "events": [],
    }
    (out / "snapshot").write_text(json.dumps(snapshot))

    def at(value: str) -> datetime:
        return datetime.fromisoformat(value)

    scan = rows["scene_scans"][0]
    started = at(scan["started_at"])
    first: dict[str, float] = {}
    for r in rows.get("scene_elements", []):
        layer = r["data"].get("layer", "")
        if layer.startswith("agent/"):
            seconds = (at(r["created_at"]) - started).total_seconds()
            first[layer] = min(first.get(layer, seconds), seconds)
    keyframes = sorted(
        (at(r["created_at"]) - started).total_seconds()
        for r in rows.get("scene_elements", [])
        if r["data"].get("class_name") == "keyframe"
    )
    timeline = {
        "scanStartedAt": scan["started_at"],
        "scanStoppedAt": scan["stopped_at"],
        "scanS": round((at(scan["stopped_at"]) - started).total_seconds(), 1),
        "firstKeyframeS": round(keyframes[0], 1) if keyframes else None,
        "firstAgentElementS": round(min(first.values()), 1) if first else None,
        "firstAgentElementByLayerS": {k: round(v, 1) for k, v in sorted(first.items())},
        "agentElements": sum(1 for e in elements if e.get("layer", "").startswith("agent/")),
    }
    (out / "timeline.json").write_text(json.dumps(timeline, indent=2) + "\n")
    print(json.dumps(timeline))


if __name__ == "__main__":
    main()
