// kbps, pose Hz, height, fps, depth Hz, mesh, raw upload
export const presets = {
  Idle: [100, 10, 360, 1, 0, 0, 0],
  Watch: [1000, 30, 720, 10, 1, 0, 0],
  Live: [5000, 30, 1080, 30, 15, 1, 0],
  Scan: [5000, 30, 1080, 30, 15, 1, 1],
} as const;
export type Level = keyof typeof presets;
export class Dial {
  pin: Level | null = null;
  private until = 0;
  private boostUntil = 0;
  boost(now: number, ms: number) {
    if (Number.isInteger(ms) && ms > 0) {
      this.boostUntil = Math.max(this.boostUntil, now + Math.min(ms, 15000));
    }
  }
  constructor(public base: Level) {}
  step(ms: number, difference: number): Level {
    if (difference >= 12) this.until = ms + 8000;
    if (this.pin || this.base === "Scan") return this.pin ?? this.base;
    if (ms < this.until) return "Live";
    return this.base === "Idle" && ms < this.boostUntil ? "Watch" : this.base;
  }
}
export function offset(sent: number, remote: number, received: number) {
  return remote - (sent + received) / 2;
}
const kinds = ["pose", "add", "update", "remove", "depth"] as const;
export type Packet = { ms: number } & (
  | { kind: "pose"; values: number[] }
  | { kind: "remove"; anchor: number }
  | { kind: "add" | "update"; anchor: number; color: number; values: number[]; indices: number[] }
  | { kind: "depth"; width: number; height: number; indices: number[] }
);
export function decode(bytes: Uint8Array): Packet {
  const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const kind = kinds[v.getUint8(1)],
    ms = Number(v.getBigUint64(2, true));
  if (v.getUint8(0) !== 1 || !kind || !Number.isSafeInteger(ms)) throw Error("Invalid live packet");
  const floats = (start: number, count: number) =>
    Array.from({ length: count }, (_, i) => v.getFloat32(start + i * 4, true));
  const shorts = (start: number, count: number) => {
    if (start + count * 2 !== bytes.length) throw Error("Length");
    return Array.from({ length: count }, (_, i) => v.getUint16(start + i * 2, true));
  };
  if (kind === "pose" && bytes.length === 38) return { kind, ms, values: floats(10, 7) };
  if (kind === "depth") {
    const width = v.getUint16(10, true),
      height = v.getUint16(12, true);
    return { kind, ms, width, height, indices: shorts(14, width * height) };
  }
  const anchor = v.getUint32(10, true);
  if (kind === "remove" && bytes.length === 14) return { kind, ms, anchor };
  if (kind !== "add" && kind !== "update") throw Error("Length");
  const n = v.getUint16(18, true),
    indices = shorts(22 + n * 12, v.getUint16(20, true));
  if (indices.length % 3 || indices.some((i) => i >= n)) throw Error("Triangles");
  return { kind, ms, anchor, color: v.getUint32(14, true), values: floats(22, n * 3), indices };
}
export function encode(p: Packet): Uint8Array {
  const floats = "values" in p ? p.values : [],
    indices = "indices" in p ? p.indices : [];
  const start = p.kind === "pose" ? 10 : p.kind === "add" || p.kind === "update" ? 22 : 14;
  const v = new DataView(new ArrayBuffer(start + floats.length * 4 + indices.length * 2));
  v.setUint8(0, 1);
  v.setUint8(1, kinds.indexOf(p.kind));
  v.setBigUint64(2, BigInt(p.ms), true);
  if ("anchor" in p) v.setUint32(10, p.anchor, true);
  if (p.kind === "depth") {
    v.setUint16(10, p.width, true);
    v.setUint16(12, p.height, true);
  }
  if ("color" in p) {
    v.setUint32(14, p.color, true);
    v.setUint16(18, floats.length / 3, true);
    v.setUint16(20, indices.length, true);
  }
  floats.forEach((x, i) => v.setFloat32(start + i * 4, x, true));
  indices.forEach((x, i) => v.setUint16(start + floats.length * 4 + i * 2, x, true));
  return new Uint8Array(v.buffer);
}
