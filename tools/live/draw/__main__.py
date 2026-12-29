import argparse
import asyncio
import signal
from contextlib import suppress

from draw.worker import run


async def main(scene: str, simulate: bool) -> None:
    task = asyncio.current_task()
    if task:
        with suppress(NotImplementedError, RuntimeError):
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    await run(scene, simulate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scene")
    parser.add_argument(
        "--simulate", action="store_true", help="Local simulated picture and no GPU"
    )
    args = parser.parse_args()
    with suppress(asyncio.CancelledError):
        asyncio.run(main(args.scene, args.simulate))
