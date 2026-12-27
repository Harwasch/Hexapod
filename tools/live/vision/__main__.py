"""python -m vision <scene URL>: estimate browser cameras on the live GPU budget."""

import argparse
import asyncio

from vision.worker import Remote, modal_remote, run

parser = argparse.ArgumentParser()
parser.add_argument("scene", help="API URL ending /scenes/<id>")
args = parser.parse_args()


async def main() -> None:
    start = modal_remote(args.scene)
    remote: Remote | None = None

    async def lazy(jpegs: list[bytes], metric: bool) -> bytes:
        # The GPU app starts on the first browser window, never for a room without one.
        nonlocal remote
        if remote is None:
            remote = await start()
        return await remote(jpegs, metric)

    await run(args.scene, lazy)


asyncio.run(main())
