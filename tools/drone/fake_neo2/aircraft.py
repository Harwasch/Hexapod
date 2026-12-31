"""Simulated Neo 2 for the isolated integration test. No radios or external sockets.

Separate loopback UDP sockets represent GATT messages and SWUDP datagrams. Implements
the aircraft side of the measured client subset independently of the Swift codecs.
"""

import argparse
import heapq
import json
import math
import os
import random
import selectors
import socket
import struct
import subprocess
import time
from functools import reduce
from operator import xor
from pathlib import Path

LOCAL = "127.0.0.1"
DEVICE = bytes((0, 0, 36)) + b"Hexapod-test".ljust(20, b"\0")


def pack(fmt, *fields):
    return struct.pack("<" + fmt, *fields)


def word(data, at):
    return struct.unpack_from("<H", data, at)[0]


def crc(data, value, polynomial):
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (polynomial if value & 1 else 0)
    return value


def frame(src, dst, seq, flags, group, code, data):
    header = pack("BH", 85, 0x400 + len(data) + 13)
    message = header + pack("BBBHBBB", crc(header, 119, 140), src, dst,
                            seq, flags, group, code) + data
    return message + pack("H", crc(message, 0x3692, 0x8408))


def parse(raw):
    if (not 13 <= len(raw) <= 1023 or raw[0] != 85 or word(raw, 1) != 1024 + len(raw)
            or crc(raw[:3], 119, 140) != raw[3]
            or crc(raw[:-2], 0x3692, 0x8408) != word(raw, len(raw) - 2)):
        raise ValueError("Invalid frame")
    return (*struct.unpack_from("<BBHBBB", raw, 4), raw[11:-2])


def route_hash(sn):
    return int.from_bytes(sn.rstrip(b"\0") + b"_0", "big") % 0xFFFFFFFB


class Aircraft:
    def __init__(self, args):
        self.args = args
        self.rng = random.Random(args.seed)
        self.video = args.video.read_bytes()
        if not 0 < len(self.video) <= 1 << 20:
            raise ValueError("Use a short Annex B loop")
        self.offset = 0
        self.ble = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ble.bind((LOCAL, 9004))
        self.udp.bind((LOCAL, 9003))
        self.approved = self.paired = False
        self.session = self.client = self.own = None
        self.prepared = self.complete = self.committed = False
        self.returned = False
        self.touchdown = None
        self.last_client = 0.0
        self.seq = self.counter = self.serial = 0
        self.sent = {}
        self.queue = []
        self.loss = self.inversions = self.max_serial = 0
        self.next_beacon = self.next_push = self.next_video = 0
        self.last = time.monotonic()
        self.x = self.y = self.z = self.yaw = 0.0
        self.axes = (0.0,) * 4
        self.last_stick = 0
        self.flight = "ground"
        self.battery = 95
        self.record = False
        self.mode = 0
        self.pitch = 0
        self.lands = 0
        self.protected = self.confirmation = self.dropped = self.faulted = False
        self.coasted = False
        self.record_at = None
        self.energy = 95.0
        self.envelope_id = 0

    def number(self):
        self.seq = (self.seq + 1) % 65536
        return self.seq

    def gatt(self, data, client):
        src, dst, seq, kind, group, code, body = parse(data)
        if (src, dst, group) != (2, 7, 7):
            return
        if code == 0x46 and seq == 0 and kind == 192 and body == bytes(1):
            self.approved = True
            return
        if kind != 64:
            return
        if code == 0x45 and len(body) == 41 and body[0] == 32:
            # Challenge and result share a notification, split across two GATT reads.
            reply = frame(7, 2, seq, 192, 7, code, bytes([0, 2]))
            reply += frame(7, 2, 0, 64, 7, 0x46, bytes([1]))
            self.ble.sendto(reply[:8], client)
            self.ble.sendto(reply[8:], client)
        elif self.approved:
            if code == 0x93 and len(body) == 24:
                self.own = bytes([4, 2, 0]) + body[4:]
                return
            values = {12: bytes(6), 7: b"\x09Simulated", 14: b"\x08loopback"}
            if self.own and code in values:
                self.ble.sendto(frame(7, 2, seq, 192, 7, code, bytes(1) + values[code]), client)
                if code == 14:
                    self.paired = True

    def datagram(self, kind, seq, data):
        header = pack("HHHB", 0x8008 + len(data), self.session, seq, kind)
        return header + bytes([reduce(xor, header)]) + data

    def deliver(self, raw):
        if self.rng.random() < self.args.loss:
            self.loss += 1
            return
        jitter = self.rng.uniform(0, self.args.delay)
        extra = self.args.delay if self.rng.random() < self.args.reorder else 0
        self.serial += 1
        heapq.heappush(self.queue, (time.monotonic() + jitter + extra, self.serial, raw))

    def stream(self, kind, data):
        hi = self.high[kind] = (self.high[kind] + 8) % 65536
        self.sent[kind, hi] = [data, 0]

    def flush(self, now):
        for (kind, seq), entry in self.sent.items():
            data, due = entry
            if due > now:
                continue
            descriptor = pack("HHII", self.low[kind], self.high[kind], 0, 256 | ((seq >> 3) & 255))
            self.deliver(self.datagram(kind, seq, descriptor + data))
            entry[1] = now + 0.12
        while self.queue and self.queue[0][0] <= now:
            _, serial, raw = heapq.heappop(self.queue)
            self.inversions += serial < self.max_serial
            self.max_serial = max(serial, self.max_serial)
            self.udp.sendto(raw, self.client)

    def forward(self, inner):
        self.envelope_id += 1
        tail = pack("IBIIBB7x", route_hash(DEVICE[3:]), 2, self.envelope_id,
                    route_hash(self.own[3:]), 1, 130)
        return frame(39, 238, self.number(), 0, 81, 1, inner + tail)

    def service(self, code, body, kind=64, seq=None):
        inner = frame(233, 238, self.number() if seq is None else seq, kind, 81, code, body)
        self.stream(3, self.forward(inner))

    def negotiate(self, code, seq, kind, b):
        if code == 65 and len(b) == 13:
            capability = pack("BBBBBIH", 0, 32, 0, 1, 0, route_hash(DEVICE[3:]), 38)
            for key in (6, 10):
                capability += pack("BBBQQ", key, 17, 32, 0, 108)
            self.service(65, capability, 128, seq)
        elif code == 2 and b[:3] == bytes([5, 4, 4]):
            self.service(8, DEVICE + self.own + bytes([5, 4, 4]))
        elif code == 8 and kind == 192 and b == DEVICE + bytes(1):
            self.prepared = True
        elif code == 6 and self.prepared:
            if kind == 64 and b == self.own + DEVICE + bytes(5):
                self.service(6, self.own + bytes(1), 128, seq)
                self.service(6, DEVICE + self.own + bytes(5))
                self.complete = True
            if kind == 192 and b == DEVICE + bytes(1) and self.complete:
                self.committed = True

    def command(self, packet, now):
        src, dst, seq, flags, group, code, b = parse(packet)
        if (src, dst, group) == (238, 233, 81):
            self.negotiate(code, seq, flags, b)
            return
        if not self.committed or src != 2:
            return
        status = 0
        if (dst, group, code) == (169, 1, 10) and len(b) == 18:
            word64 = int.from_bytes(b[2:10], "little")
            self.axes = tuple((((word64 >> shift) & 2047) - 1024) / scale
                              for shift, scale in zip((8, 19, 30, 41), (396, 396, 264, 396)))
            self.last_stick = now
            return
        if (dst, group, code) == (3, 3, 42) and len(b) == 1:
            if b[0] == 1 and self.flight == "ground" and self.battery > 20:
                self.flight = "takeoff"
            elif b[0] == 2:
                self.lands += 1
                if self.flight not in ("ground", "landing") and not self.args.ignore_land:
                    self.flight = "landing"
                    self.confirmation = self.args.confirm
                    self.protected = self.args.protected or self.confirmation
                    if self.protected:
                        print("Protected hover", flush=True)
            elif b[0] == 30 and self.confirmation:
                self.confirmation = self.protected = False
                print("Confirmed 0x1E", flush=True)
            elif b[0] == 31 and not self.confirmation and self.lands:
                self.protected = False
                self.flight = "landing"
                print("Override 0x1F", flush=True)
            else:
                status = 2
        elif (dst, group, code) == (1, 2, 16) and b == bytes([1]):
            self.mode = 1
        elif (dst, group, code) == (1, 2, 2) and self.mode == 1 and len(b) == 1:
            self.record = bool(b[0]) and self.flight == "flying"
            if self.record:
                self.record_at = now
        elif (dst, group, code) == (4, 4, 20) and len(b) == 8:
            self.pitch = struct.unpack_from("<h", b, 4)[0]
        else:
            raise ValueError("Unexpected command")
        answer = frame(dst, src, seq, 128, group, code, bytes([status]))
        self.stream(3, answer if dst == 3 else self.forward(answer))

    def input(self, data, client):
        if (not self.paired or not 8 <= len(data) <= 1472 or word(data, 0) != 0x8000 + len(data)
                or reduce(xor, data[:8]) != 0):
            return
        session = word(data, 2)
        if data[6] == 0 and len(data) == 48:
            if self.dropped and session != self.session:
                self.dropped = self.prepared = self.complete = self.committed = False
                self.queue.clear()
                self.sent.clear()
                self.session = None
                print("Rejoined", flush=True)
            if self.session is None:
                self.session, self.client = session, client
                self.low = {2: word(data, 8), 3: word(data, 8)}
                self.high = self.low.copy()
            if (session, client) == (self.session, self.client):
                self.deliver(self.datagram(0, 0, pack("BHBBH", 1, 3, 0, 2, 8000)))
            return
        if self.dropped or (session, client, data[6]) != (self.session, self.client, 4):
            return
        offset = 8
        for kind in (2, 3):
            if offset + 8 > len(data):
                return
            ack = word(data, offset) & 0xFFF8
            offset += 8 + (word(data, offset + 4) + 3) // 4
            n = (ack - self.low[kind]) % 65536
            if n <= (self.high[kind] - self.low[kind]) % 65536:
                for _ in range(n // 8):
                    self.low[kind] = (self.low[kind] + 8) % 65536
                    self.sent.pop((kind, self.low[kind]), None)
        if len(data) < offset + 10 or word(data, offset + 8) != len(data) - offset - 10:
            return
        self.last_client = time.monotonic()
        payload = data[offset + 10:]
        if payload:
            src, dst, _, _, group, code, body = parse(payload)
            if (src, dst, group, code) == (59, 233, 81, 1) and len(body) >= 35:
                source, dest = struct.unpack_from("<I5xI", body, len(body) - 22)
                if source == route_hash(self.own[3:]) and dest in (0xFFFFFFFF, route_hash(DEVICE[3:])):
                    self.command(body[:-22], time.monotonic())

    def physics(self, now):
        dt, self.last = min(0.1, now - self.last), now
        if (self.record_at and now - self.record_at > 0.3 and self.args.drop
                and not self.faulted):
            self.dropped = self.faulted = True
            self.queue.clear()
            print("Radio silent", flush=True)
        inertial = self.dropped or (self.args.suspend and self.record)
        if inertial and now - self.last_stick > 0.25 and not self.coasted and any(self.axes):
            self.coasted = True
            print("Residual motion", flush=True)
        if self.args.suspend and self.coasted and now - self.last_stick > 3 and not self.faulted:
            self.faulted = True
            print("Still airborne without watchdog", flush=True)
            # The owner stopped acknowledging both streams. Retire only the transport,
            # preserving the simulated aircraft and its motion for the next session.
            self.dropped = True
            self.queue.clear()
        timeout = 0.8 if inertial else 0.25
        right, forward, up, turn = self.axes if now - self.last_stick < timeout else (0.0,) * 4
        vx = vz = 0.0
        if self.flight == "takeoff":
            vy = 0.8
            if self.y >= 1.0:
                self.flight = "flying"
        elif self.flight == "landing":
            vy = 0 if self.protected else -0.8
        elif self.flight == "flying":
            self.yaw = (self.yaw + turn * dt + math.pi) % math.tau - math.pi
            vx = right * math.cos(self.yaw) + forward * math.sin(self.yaw)
            vz = right * math.sin(self.yaw) - forward * math.cos(self.yaw)
            vy = up * 0.8
        else:
            vy = 0
        self.x += vx * dt
        self.z += vz * dt
        self.y = max(0, self.y + vy * dt)
        if self.flight == "landing" and self.y == 0:
            self.flight, self.record, vy = "ground", False, 0
            self.returned = True
        if self.dropped:
            return
        if self.flight != "ground":
            self.energy = max(0, self.energy - dt * 100 / 720)
            if not self.args.frozen:
                self.battery = self.energy
            elif self.energy < 94 and not self.faulted:
                self.faulted = True
                print("Gauge frozen", flush=True)
        if self.args.low_battery and self.record:
            self.battery = 12
        if now >= self.next_push:
            self.next_push = now + 0.05
            sample = {
                "time": now,
                "velocity": [vx, vy, vz],
                "height": self.y,
                "yaw": self.yaw,
                "pitch": math.radians(self.pitch / 10),
                "battery": self.battery,
                "flight": {"ground": "grounded", "takeoff": "takingOff"}.get(self.flight, self.flight),
            }
            print(json.dumps(sample, allow_nan=False), file=self.receiver.stdin, flush=True)
            packet = json.loads(self.receiver.stdout.readline())
            if packet is not None:
                self.controller_push(packet)
        if now >= self.next_video:
            self.next_video = now + 0.025
            data = self.video[self.offset:self.offset + 600]
            self.offset = (self.offset + len(data)) % len(self.video)
            self.stream(2, data)

    def controller_push(self, packet):
        motion = bytes(packet["motion"])
        power = bytes(packet["power"])
        if self.args.frozen:
            power = power[:8] + bytes([self.battery]) + power[9:]
        camera = bytes([128 if self.record else 0, 0, 0, 0, self.mode]) + bytes(55)
        frames = frame(3, 2, self.number(), 0, 3, 85, power)
        frames += self.forward(frame(1, 2, self.number(), 0, 2, 128, camera))
        frames += self.forward(frame(4, 2, self.number(), 0, 4, 5, bytes(packet["gimbal"])))
        if self.args.false_ground and self.record and not self.faulted:
            motion = bytes(85)
            self.faulted = True
            print("False ground", flush=True)
        if self.args.confirm:
            flag = 32 if self.confirmation else 0
            frames += frame(3, 14, self.number(), 0, 3, 83, pack("I", flag))
        if os.getenv("DRONE_READINGS") != "missing" and not (
                self.args.low_battery and self.record and self.flight == "flying"):
            frames += frame(3, 14, self.number(), 0, 3, 67, motion)
        self.stream(3, frames)

    def run(self):
        selector = selectors.DefaultSelector()
        selector.register(self.ble, selectors.EVENT_READ, self.gatt)
        selector.register(self.udp, selectors.EVENT_READ, self.input)
        end = time.monotonic() + 60
        print("Simulated Neo 2 ready", flush=True)
        while time.monotonic() < end:
            for key, _ in selector.select(0.005):
                data, client = key.fileobj.recvfrom(2048)
                if client[0] == LOCAL:
                    try:
                        key.data(data, client)
                    except (ValueError, struct.error):
                        continue
            if self.session is None:
                continue
            now = time.monotonic()
            if now >= self.next_beacon:
                self.next_beacon = now + 0.4
                beacon = bytearray(55)
                beacon[:24] = bytes([5]) + DEVICE
                beacon[24:27] = bytes([5, 4, 4])
                beacon[49:54] = bytes([9, 0, 64, 2, 1])
                self.service(19, beacon, 0)
            if self.complete:
                self.physics(now)
            if not self.dropped:
                self.flush(now)
            if len(self.sent) > 400:
                raise RuntimeError("Receive window stalled")
            if self.returned:
                self.touchdown = now
                print(f"Simulated touchdown, LAND requests {self.lands}, "
                      f"lost {self.loss}, reordered {self.inversions}", flush=True)
                self.returned = False
            # The test runner can outlive its disconnected client. End this single
            # sortie only after physical touchdown and two seconds of radio silence.
            if (self.touchdown is not None and self.flight == "ground"
                    and now - max(self.last_client, self.touchdown) >= 2):
                print("Ground session closed", flush=True)
                return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--loss", type=float, default=0)
    parser.add_argument("--delay", type=float, default=0, help="maximum jitter in seconds")
    parser.add_argument("--reorder", type=float, default=0)
    parser.add_argument("--ignore-land", action="store_true")
    for flag in ("confirm", "protected", "drop", "frozen", "false-ground", "suspend"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--low-battery", action="store_true")
    parser.add_argument("--video", type=Path, default=Path(__file__).with_name("chart.hevc"))
    args = parser.parse_args()
    directory = Path(__file__).resolve().parents[3] / ".swift-scratch/DroneKit/debug"
    binary = os.getenv("CONTROLLER_PACKETS", directory / "ControllerPackets")
    with subprocess.Popen([binary, str(args.seed)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as receiver:
        aircraft = Aircraft(args)
        aircraft.receiver = receiver
        aircraft.run()
