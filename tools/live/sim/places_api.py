"""Two-stage admission with a growing baseline. Run only on an isolated dev-up stack."""

import asyncio
import sys
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
import numpy as np

from link import post, scene_headers
from register.solve import errors
from sim.places import STARTS, evidence, walk
from sim.tapo import baseline


async def bench(api: str) -> None:
    if urlsplit(api).hostname != "127.0.0.1":
        raise ValueError("Local stack only")
    root = api + "/scenes"
    here = {"latitude": 0, "longitude": 0}
    phone = {"name": "Simulated revisit", "simulated": True, "location": here}
    same = baseline()
    similar = baseline(919)
    different = baseline(935)
    different.triangles *= [1.3, 1, 1.15]
    scan = str(uuid4())
    base = await post(
        root + "/phone",
        {**phone, "scanId": scan, "choice": "new", "keyframes": evidence(walk(same, None, 83)[0])},
    )
    place = base["sceneId"]
    results = []
    negatives = []
    async with aiohttp.ClientSession(headers=scene_headers()) as http:

        async def delete(key: str) -> None:
            async with http.delete(root + "/" + key) as r:
                if r.status != 404:
                    r.raise_for_status()

        try:
            await post(root + "/phone/" + scan + "/stop", {})
            for label, room in (
                ("same", same),
                ("similar", similar),
                ("different", different),
                ("far", same),
            ):
                for index, start in enumerate(STARTS):
                    frames, truth = walk(room, start, index + 107)
                    burst = evidence(frames)
                    key = str(uuid4())
                    hint = here if label != "far" else {**here, "longitude": 1}
                    before = perf_counter()
                    initial = await post(
                        root + "/phone",
                        {
                            **phone,
                            "scanId": key,
                            "location": hint,
                            "provisional": True,
                            "keyframes": burst[:1],
                        },
                    )
                    provisional = initial["sceneId"]
                    admitted = perf_counter() - before
                    try:
                        # Pre-rendered frames become available at the real phone cadence.
                        if label == "same":
                            await asyncio.sleep(max(0, 2.6 - admitted))
                        tick = perf_counter()
                        result = await post(root + "/phone/" + key + "/match", {"keyframes": burst})
                        latency = perf_counter() - tick
                        landed = result["sceneId"] == place
                        if label == "same":
                            error = (
                                errors(np.array(result["pose"]), truth)
                                if landed
                                else (np.inf, np.inf)
                            )
                            results.append((*error, admitted, latency, perf_counter() - before))
                            print(
                                label, index, result["result"], np.round(results[-1], 4), flush=True
                            )
                            await post(root + "/phone/" + key + "/stop", {})
                        else:
                            negatives.append(landed)
                            print(label, index, result["result"], flush=True)
                            assert result["result"] == "new" and result["sceneId"] == provisional
                    finally:
                        await delete(provisional)
            print(
                "cm deg start_s match_s total_s p50/p95", np.percentile(results, [50, 95], axis=0)
            )
            print("false merges", sum(negatives), "/", len(negatives))
            async with http.get(root + "/" + place + "/snapshot") as r:
                assert len((await r.json())["scans"]) == len(STARTS) + 1
            assert np.all(np.array(results)[:, :2] < [2, 0.5])
        finally:
            await delete(place)


if __name__ == "__main__":
    asyncio.run(bench(sys.argv[1]))
