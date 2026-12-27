"""Read-only evidence replay. No LiveKit grant, POST, model subscription or Modal call."""

import argparse
import asyncio
import json
from pathlib import Path

import aiohttp

from agent.analysis_tools import validate
from agent.evidence import Row, Window, decode, simulated_sensors, stored_digest
from agent.judge import classical, evaluate, perceptual, score
from agent.model_ratchet import assess
from link import scene_headers


def compare(views: Window, versions: list[list[Row]]) -> Row:
    if not views.training or not views.held:
        raise ValueError("not enough distinct RGB-D observations")
    distance = perceptual()
    previous: list[Row] = []
    baseline = None
    steps = []
    for objects in versions:
        candidate = validate(objects)
        result = evaluate(views.training, views.held, previous, candidate, distance)
        decision = assess(result["samples"], [f.ref for f in views.held])
        if baseline is None:
            baseline = decision.before
        steps.append(
            {
                "metrics": decision.score,
                "improved": decision.improved,
                "comparison": decision.comparison,
            }
        )
        previous = candidate
    if baseline is None:
        baseline = score(classical(views.training), views.held, distance)["metrics"]
    return {
        "training": len(views.training),
        "held": len(views.held),
        "simulated": any(f.simulated for f in views.training + views.held),
        "classical": baseline,
        "versions": steps,
        "modalCents": 0,
    }


async def replay(source: str, candidates: list[Path]) -> Row:
    remote = source.startswith(("https://", "http://127.0.0.1:", "http://localhost:"))
    async with aiohttp.ClientSession(headers=scene_headers(modeling=True)) as session:
        digests: dict[str, bytes] = {}

        async def read(path: str) -> bytes:
            if not remote:
                return (Path(source) / path).read_bytes()
            async with session.get(
                source.rstrip("/") + "/" + path, allow_redirects=False
            ) as response:
                if response.status != 200:
                    raise ValueError(f"scene read failed ({response.status})")
                if path.startswith("previews/"):
                    digests[path] = stored_digest(response.headers)
                return await response.read()

        snapshot = json.loads(await read("snapshot"))
        simulated = simulated_sensors(snapshot)
        frames = []
        rows = sorted(
            [e for e in snapshot["elements"] if e["layer"] == "photo" and e["class"] == "keyframe"],
            key=lambda e: e["version"],
        )
        for row in rows[-128:]:
            path = f"previews/{int(row['version'])}"
            blob = await read(path)
            simulated_row = bool(set(row["evidenceRefs"]) & simulated)
            frames.append(decode(row, blob, simulated_row, digests.get(path)))
        split = Window.split(frames)
        versions = [json.loads(p.read_text()) for p in candidates]
        if not versions and remote:
            status = json.loads(await read("agent"))
            for info in status["versions"]:
                draft = json.loads(await read(f"agent/versions/{int(info['version'])}"))
                versions.append(draft["objects"])
        return compare(split, versions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="scene URL or folder with snapshot and previews/<version>")
    parser.add_argument("versions", type=Path, nargs="*")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args.source, args.versions)), allow_nan=False))
