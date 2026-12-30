import type { devices } from "../devices";
import type { Sensor } from "../room";
import type { Snapshot } from "../store";
import type { Axis, Span } from "./axis";

const PHONES = ["--phone-1", "--phone-2", "--phone-3"];
const CAMERAS = ["--camera-1", "--camera-2", "--camera-3", "--camera-4", "--camera-5"];

type Group = ReturnType<typeof devices<Sensor>>[number];
export const isPhone = (s: Pick<Sensor, "color">) => s.color === 0xffb400;

/** One colour per device, the same in the sensor list and on the line. */
export function tints(groups: Group[]): Map<string, string> {
  let phones = 0;
  let cameras = 0;
  const out = new Map<string, string>();
  for (const { primary, members } of groups) {
    const list = isPhone(primary) ? PHONES : CAMERAS;
    const tint = list[(isPhone(primary) ? phones++ : cameras++) % list.length] ?? "--camera-1";
    for (const m of members) out.set(m.id, tint);
  }
  return out;
}

export interface Lane {
  id: string;
  name: string;
  phone: boolean;
  tint: string;
  spans: Span[];
}

type Scans = NonNullable<Snapshot["scans"]>;

/**
 * When each device recorded. A phone's times are its scans. A camera's are what the server kept
 * (`seen`) and what this page saw itself. A device with no known time has no line.
 */
export function lanes(
  groups: Group[],
  scans: Scans,
  seen: ReadonlyMap<string, Span[]>,
  now: number,
): Lane[] {
  const colours = tints(groups);
  const span = (scan: Scans[number]): Span => ({
    start: Date.parse(scan.startedAt),
    end: scan.stoppedAt ? Date.parse(scan.stoppedAt) : now,
  });
  const known = new Set(groups.flatMap((g) => g.members.map((m) => m.id)));
  const out = groups.map(({ primary, members }): Lane => {
    const ids = new Set(members.map((m) => m.id));
    return {
      id: primary.deviceId ?? primary.name,
      name: primary.name,
      phone: isPhone(primary),
      tint: colours.get(primary.id) ?? "--camera-1",
      spans: [
        ...scans.filter((s) => s.sensorId && ids.has(s.sensorId)).map(span),
        ...members.flatMap((m) => seen.get(m.id) ?? []),
      ],
    };
  });
  // Scans whose phone is no longer listed still happened.
  const rest = scans.filter((s) => !s.sensorId || !known.has(s.sensorId)).map(span);
  const phone = out.find((l) => l.phone);
  if (phone) phone.spans.push(...rest);
  else if (rest.length)
    out.unshift({ id: "scan", name: "Scan", phone: true, tint: "--phone-1", spans: rest });
  return out.filter((l) => l.spans.length > 0);
}

/** The least a device's stretch takes on screen, px: a minute's scan in a whole camera day. */
export const SHORT = 7;

/** The end of the short stretch drawn at `x`, where all of it has been seen, if one is. */
export function shortAt(lanes: Lane[], axis: Axis, wide: number, x: number) {
  for (const { spans } of lanes)
    for (const { start, end } of spans) {
      const a = axis.toX(start) * wide;
      const b = axis.toX(end) * wide;
      if (b - a < SHORT && Math.abs((a + b) / 2 - x) <= SHORT / 2 + 1) return end;
    }
  return undefined;
}
