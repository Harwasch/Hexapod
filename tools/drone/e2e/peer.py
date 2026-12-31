"""Private aircraft side of the loopback experiment, plus the Linux video decoder."""

import hashlib
import json
import math
import signal
import struct
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "fake_neo2"))
from aircraft import Aircraft, frame, pack


def decode():
    codec = av.CodecContext.create("hevc", "r")
    codec.thread_count = 1
    if sys.argv[1] == "decode-ready":
        sys.stdout.buffer.write(bytes([1]))
        sys.stdout.buffer.flush()
    while header := sys.stdin.buffer.read(4):
        (n,) = struct.unpack("<I", header)
        if not 0 < n <= 4 << 20:
            raise ValueError("Bad unit size")
        data = sys.stdin.buffer.read(n)
        (image,) = codec.decode(av.Packet(data))
        if image.is_corrupt or (image.width, image.height) != (480, 270):
            raise ValueError("Bad picture")
        sys.stdout.buffer.write(hashlib.sha256(data).hexdigest().encode())
        sys.stdout.buffer.write(image.to_ndarray(format="gray").tobytes())
        sys.stdout.buffer.flush()


class WorldPeer(Aircraft):
    def __init__(self, world, directory, fault):
        super().__init__(
            SimpleNamespace(
                seed=2,
                loss=0,
                delay=0,
                reorder=0,
                ignore_land=False,
                confirm=False,
                protected=False,
                video=HERE.parent / "fake_neo2/chart.hevc",
            )
        )
        self.world, self.directory, self.fault = world, directory, fault
        self.codec = av.CodecContext.create("libx265", "w")
        self.codec.width, self.codec.height = 480, 270
        self.codec.pix_fmt = "yuv420p"
        self.codec.time_base = Fraction(1, 1000000)
        self.codec.options = {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x265-params": "keyint=1:repeat-headers=1:aud=1:pools=none:frame-threads=1:log-level=error:crf=21",
        }
        self.started = self.fault_time = None
        self.takeoff = self.land = False
        self.index = 0

    def input(self, data, client):
        if self.fault == "loss" and self.fault_time:
            return
        # The adapter opens a new connection after a watchdog interruption.
        # Let fake_neo2 negotiate that session from scratch. Never transfer
        # the old peer's motion or queued video into the new stream.
        if self.complete and len(data) == 48 and data[6] == 0 and client != self.client:
            self.dropped = True
            self.axes = (0,) * 4
        super().input(data, client)

    def command(self, packet, now):
        previous = self.flight
        super().command(packet, now)
        self.takeoff |= previous == "ground" and self.flight == "takeoff"
        self.land |= previous != "landing" and self.flight == "landing"
        if self.started is None and self.record:
            self.started = now

    def physics(self, now):
        # This fixture remains powered until the phone closes its session.
        # The base peer otherwise exits two seconds after a quiet touchdown.
        if self.flight == "ground":
            self.touchdown = None
        if now < self.next_push:
            return
        self.next_push = now + 0.04
        if self.started and now - self.started > 2 and not self.fault_time:
            self.fault_time = now
            if self.fault == "loss":
                self.dropped = True
                self.queue.clear()
            if self.fault == "suspend":
                self.directory.joinpath("suspend").touch()
        fault = (
            self.fault if self.fault_time and self.fault not in ("phone", "web") else ""
        )
        right, forward, up, turn = (
            self.axes if now - self.last_stick < 0.25 else (0,) * 4
        )
        image = (
            now >= self.next_video
            # Leave space for telemetry and retransmissions on a busy link.
            and len(self.sent) < 48
            and not self.dropped
        )
        command = {
            "dt": min(now - self.last, 0.25),
            "pitch": math.radians(self.pitch / 10),
            "sticks": {"right": right, "forward": forward, "up": up, "turn": turn},
            "launch": self.takeoff,
            "land": self.land,
            "image": image,
            "vehicle": self.land and fault == "vehicle",
            "loss": fault == "loss",
        }
        self.takeoff = self.land = False
        self.last = now
        self.world.stdin.write(json.dumps(command).encode() + b"\n")
        self.world.stdin.flush()
        state = json.loads(self.world.stdout.readline())
        old = self.flight
        self.flight = {
            "grounded": "ground",
            "takingOff": "takeoff",
            "flying": "flying",
            "landing": "landing",
        }[state["flight"]]
        self.returned = old != "ground" and self.flight == "ground"
        if self.returned:
            self.record = False
        state.update(record=self.record, lands=self.lands, fault=fault, command=command)
        if image:
            self.next_video = now + 0.09
            data = self.world.stdout.read(480 * 270 * 3)
            rgb = np.frombuffer(data, np.uint8).reshape(270, 480, 3)
            picture = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            picture.pts = round(state["time"] * 1e6)
            (packet,) = self.codec.encode(picture)
            unit = bytes(packet)
            # SEI user data carries a distinct counter even in a motionless hover.
            marker = (
                b"\x00\x00\x00\x01\x4e\x01\x05\x18"
                + b"Simulated camera"
                + f"{self.index:08d}".encode()
                + b"\x80"
            )
            unit = marker + unit
            state["id"] = hashlib.sha256(unit).hexdigest()
            state["index"] = self.index
            self.directory.joinpath(f"{self.index:05d}.hevc").write_bytes(unit)
            self.index += 1
            for i in range(0, len(unit), 1250):
                self.stream(2, unit[i : i + 1250])
        with self.directory.joinpath("truth.jsonl").open("a") as log:
            print(json.dumps(state), file=log)
        if self.dropped:
            if self.returned:
                raise SystemExit
            return
        power = bytearray(10)
        power[8] = 20 if fault == "reserve" else 95
        t = state["telemetry"]
        yaw = t.get("attitude", [0, 0, 0])[1]
        v = state["velocity"]
        motion = bytearray(85)
        struct.pack_into(
            "<4h",
            motion,
            16,
            *(round(x * 10) for x in [t.get("height", 0), -v[2], v[0], -v[1]]),
        )
        struct.pack_into(
            "<h", motion, 28, round(math.degrees(math.remainder(yaw, math.tau)) * 10)
        )
        motion[30] = 12 if self.flight == "landing" else 6
        motion[32] = {"ground": 0, "takeoff": 8, "flying": 12, "landing": 12}[
            self.flight
        ]
        camera = bytes([128 if self.record else 0, 0, 0, 0, self.mode]) + bytes(55)
        pitch = round(math.degrees(t.get("gimbalPitch", 0)) * 10)
        payload = frame(3, 2, self.number(), 0, 3, 85, power)
        payload += self.forward(frame(1, 2, self.number(), 0, 2, 128, camera))
        payload += self.forward(
            frame(4, 2, self.number(), 0, 4, 5, pack("h48x", pitch))
        )
        self.stream(3, payload + frame(3, 14, self.number(), 0, 3, 67, motion))


if __name__ == "__main__":
    if sys.argv[1] in ("decode", "decode-ready"):
        decode()
    else:
        _, binary, site, path, fault = sys.argv
        with subprocess.Popen(
            [binary, "world", site], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as world:
            signal.signal(signal.SIGTERM, lambda *_: sys.exit())
            WorldPeer(world, Path(path), fault).run()
