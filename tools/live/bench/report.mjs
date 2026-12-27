import { readFileSync, writeFileSync } from "node:fs";
import os from "node:os";
const runs = JSON.parse(readFileSync(0, "utf8"));
// tools/bench/overnight.sh keeps the raw windows, so a preset with no samples is still a number.
if (process.env.SCENE_BENCH_RAW) writeFileSync(process.env.SCENE_BENCH_RAW, JSON.stringify(runs));
const percentile = (values, f) => values.sort((a, b) => a - b)[Math.ceil(values.length * f) - 1];
const pair = (values) => [0.5, 0.95].map((f) => percentile(values, f)).join(" / ");
const lines = [
  "# Live Reality · room measurements",
  "",
  new Date().toLocaleDateString("en-CA") +
    " · " +
    os.hostname() +
    " · " +
    os.cpus()[0].model +
    " · " +
    os.type() +
    " " +
    os.release(),
  "",
  "Loopback, Chromium at 1440 × 900, SwiftShader, LiveKit SFU. The simulated phone and the go2rtc synthetic RTSP camera run together. Each pin settles for 2.5 seconds before a 10-second window. Reproduce with `tools/live/bench/run.sh`.",
  "",
  "## Latency in ms (p50 / p95)",
  "",
  "The publisher stamps Unix ms before packing. The browser records data arrival and the return of the first Three.js render call after applying the packet. This includes frame scheduling and draw submission. Display scanout is outside the measurement. Both endpoints use the host clock.",
  "",
  "| Preset | Topic | Count | Send to draw | Receive to draw | Send to receive |",
  "|---|---|---:|---:|---:|---:|---:|",
];
for (const run of runs) {
  for (const topic of ["pose", "mesh"]) {
    const samples = run.samples.filter((s) => s.topic === topic);
    if (!samples.length) {
      if (topic === "mesh" && ["Idle", "Watch"].includes(run.level)) continue;
      throw Error("Missing " + topic);
    }
    lines.push(
      "| " +
        [
          run.level,
          topic,
          samples.length,
          pair(samples.map((s) => s.drawn - s.ms)),
          pair(samples.map((s) => s.drawn - s.received)),
          pair(samples.map((s) => s.received - s.ms)),
        ].join(" | ") +
        " |",
    );
  }
}
lines.push(
  "",
  "## Received Mbit/s",
  "",
  "Video uses the delta of inbound-rtp bytesReceived in browser WebRTC stats per subscribed track. Data counts application payload bytes by sending participant, including depth, control and timing. Transport overhead and background raw upload are excluded. The fixed camera sees a static scene. Encoder ceilings do not prescribe actual content rates.",
  "",
  "| Preset | Sensor | Video | Data | Mean total | Total p50 / p95 (1 s) |",
  "|---|---|---:|---:|---:|---:|",
);
for (const { level, before, after, readings } of runs) {
  for (const track of after.tracks) {
    const first = before.tracks.find((t) => t.name === track.name);
    const rate = (k) => ((track[k] - first[k]) * 8) / (after.time - before.time) / 1000;
    const video = rate("video"),
      data = rate("data");
    if (!(video > 0 && data > 0)) throw Error("No media for " + track.name + " " + level);
    const totals = readings.slice(1).map((end, i) => {
      const bytes = (r) => {
        const t = r.tracks.find((t) => t.name === track.name);
        return t.video + t.data;
      };
      return (
        ((bytes(end) - bytes(readings[i])) * 8) /
        (end.time - readings[i].time) /
        1000
      ).toFixed(3);
    });
    lines.push(
      "| " +
        [
          level,
          track.name,
          ...[video, data, video + data].map((n) => n.toFixed(3)),
          pair(totals),
        ].join(" | ") +
        " |",
    );
  }
}
writeFileSync(
  process.env.SCENE_REPORT ?? new URL("../../../docs/live-link-benchmark.md", import.meta.url),
  lines.join("\n") + "\n",
);
