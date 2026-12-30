import type { Packet } from "@twin/live";
import type { Snapshot } from "./store";

interface Entry {
  id: string;
  packet: Packet;
  color: number;
}

// Raw room packets are transient. Retain recent anchor deltas and poses separately
// from the durable tile timeline. Never substitute a later packet on rewind.
export function journal() {
  const entries: Entry[] = [];
  let weight = 0;
  function size(p: Packet) {
    return ("values" in p ? p.values.length : 0) + ("indices" in p ? p.indices.length : 0) + 16;
  }
  function record(id: string, packet: Packet, color: number) {
    if (packet.kind === "depth") return;
    entries.push({ id, packet, color });
    weight += size(packet);
    if (weight > 2000000 || entries.length > 12000) {
      for (const e of entries.splice(0, Math.max(1, Math.floor(entries.length / 5))))
        weight -= size(e.packet);
    }
  }
  function replay(t: number, sensors: Snapshot["sensors"]) {
    const anchors = new Map<string, Entry>();
    const paths = new Map<string, Entry[]>();
    const unavailable = new Set<string>();
    for (const s of sensors) {
      if (s.calibration?.registration === "lost" || s.calibration?.registration === "drift") {
        unavailable.add(s.id);
        continue;
      }
      if (s.calibration)
        paths.set(s.id, [
          {
            id: s.id,
            packet: {
              kind: "pose",
              ms: Date.parse(s.calibration.createdAt),
              values: s.calibration.pose,
            },
            color: s.kind === "phone" ? 0xffb400 : 0xffffff,
          },
        ]);
    }
    for (const e of entries) {
      const p = e.packet;
      if (p.ms > t) continue;
      if (p.kind === "pose") {
        if (unavailable.has(e.id)) continue;
        const path = paths.get(e.id) ?? [];
        path.push(e);
        paths.set(e.id, path);
      } else if ("anchor" in p) {
        const key = e.id + ":" + String(p.anchor);
        if (p.kind === "remove") anchors.delete(key);
        else anchors.set(key, e);
      }
    }
    return [...anchors.values(), ...Array.from(paths.values()).flatMap((path) => path.slice(-600))];
  }
  return { record, replay };
}
