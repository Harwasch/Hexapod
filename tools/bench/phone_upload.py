"""Scaled phone upload against an in-process fake object store. Python 3.11+, no services.

    python3 tools/bench/phone_upload.py --mbps 5 --latency-ms 80 --scale 32
    python3 tools/bench/phone_upload.py --bytes 2000000000

Default four-minute model: 4K HEVC at 55 Mbit/s (412.5 MB/min) plus one
256x192 Float32 depth and UInt8 confidence plane per frame at 15 fps. Override
--bytes for measured archives, different depth formats or live omissions.

--mbps is decimal MB/s *per connection*. Scale divides file bytes, part bytes
and PUT delay together, preserving part count. Wall time is measured. Projected
seconds, throughput and peak extra disk use original sizes. Disk includes the
archive and live staged bodies, excluding source, metadata and OS-owned copies.
The fake store reads and checks each body, then acknowledges after the link delay.
No shared uplink ceiling, iOS scheduling, TLS, API round trips or retries are modeled.
"""

import argparse
import asyncio
import math
import shutil
import tempfile
import time
from pathlib import Path

MIB = 1 << 20
SCAN = 240 * (55_000_000 // 8 + 256 * 192 * 5 * 15)


class FakeStore:
    def __init__(self, connections, args):
        self.slots = asyncio.Semaphore(connections)
        self.args = args
        self.confirmed = 0

    async def put(self, body, size, marker):
        async with self.slots:
            data = body.read_bytes()
            if data != marker * math.ceil(size / self.args.scale):
                raise ValueError("staged body differs from source")
            delay = self.args.latency_ms / 1000 + size / (self.args.mbps * 1e6)
            await asyncio.sleep(delay / self.args.scale)
            self.confirmed += size
            body.unlink()
            return size


async def run(args, legacy):
    connections, part, limit = (1, 8 * MIB, 128) if legacy else (4, 16 * MIB, 8)
    store = FakeStore(connections, args)
    sizes = [min(part, args.bytes - offset) for offset in range(0, args.bytes, part)]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "source"
        with source.open("wb") as output:
            for number, size in enumerate(sizes):
                output.write(bytes([number % 251]) * math.ceil(size / args.scale))
        start = time.monotonic()
        if legacy:
            source = Path(shutil.copyfile(source, root / "capture.hexcap"))
        disk = peak = args.bytes if legacy else 0
        pending = set()
        with source.open("rb") as recording:
            number = 0
            while number < len(sizes) or pending:
                # Old passes drain up to four signed windows. The new phone refills
                # at four remaining bodies, then signs again after 32 parts.
                if not pending or (not legacy and len(pending) <= connections and number % 32):
                    count = min(limit - len(pending), 32 - number % 32 if not legacy else limit)
                    for _ in range(min(count, len(sizes) - number)):
                        size = sizes[number]
                        body = root / f"part-{number}.body"
                        body.write_bytes(recording.read(math.ceil(size / args.scale)))
                        disk += size
                        peak = max(peak, disk)
                        marker = bytes([number % 251])
                        pending.add(asyncio.create_task(store.put(body, size, marker)))
                        number += 1
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                disk -= sum(task.result() for task in done)
        wall = time.monotonic() - start
        assert store.confirmed == args.bytes and not list(root.glob("*.body"))
        projected = wall * args.scale
        return len(sizes), wall, projected, args.bytes / projected / 1e6, peak / MIB


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bytes", type=int, default=SCAN)
    parser.add_argument("--mbps", type=float, default=5)
    parser.add_argument("--latency-ms", type=float, default=80)
    parser.add_argument("--scale", type=int, default=32)
    args = parser.parse_args()
    if not (args.bytes > 0 and args.scale > 0 and 0 < args.mbps < math.inf and 0 <= args.latency_ms < math.inf):
        parser.error("positive bytes, scale and bandwidth, nonnegative latency required")
    print(f"{args.bytes} bytes, {args.mbps} MB/s per connection, {args.latency_ms} ms, {args.scale}x scale")
    print("configuration     parts   wall s   projected s    MB/s   peak extra MiB")
    for legacy, label in [(True, "old 1 x 8 MiB"), (False, "new 4 x 16 MiB")]:
        parts, wall, projected, rate, peak = await run(args, legacy)
        print(f"{label:17} {parts:5} {wall:8.2f} {projected:13.2f} {rate:7.2f} {peak:16.2f}")


if __name__ == "__main__":
    asyncio.run(main())
