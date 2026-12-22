interface Row {
  id: string;
  name: string;
  kind?: string;
  color?: number;
  deviceId?: string | null;
  track?: unknown;
  level?: unknown;
}

const phone = (s: Row) => s.kind === "phone" || s.color === 0xffb400;

/**
 * One entry per physical device. Each scan or retry of the same phone can
 * register a new sensor. Group by the server's `deviceId` when present.
 * Older rosters lack it, so phones with the same name merge, unless more
 * than one of them is streaming right now (then they are separate phones).
 */
export function devices<S extends Row>(sensors: S[]): { primary: S; members: S[] }[] {
  const groups = new Map<string, S[]>();
  for (const s of sensors) {
    const key = s.deviceId
      ? "device:" + s.deviceId
      : phone(s)
        ? "name:" + s.name
        : "sensor:" + s.id;
    groups.set(key, [...(groups.get(key) ?? []), s]);
  }
  const result: { primary: S; members: S[] }[] = [];
  for (const [key, members] of groups) {
    const live = members.filter((s) => s.track);
    if (key.startsWith("name:") && live.length > 1) {
      const idle = members.filter((s) => !s.track);
      live.forEach((s, i) => result.push({ primary: s, members: i ? [s] : [s, ...idle] }));
      continue;
    }
    const primary =
      live[0] ?? members.find((s) => s.level !== undefined) ?? members[members.length - 1];
    if (primary) result.push({ primary, members });
  }
  return result;
}

/** A grouped snapshot still admits each per-visit LiveKit identity. */
export function expandRoster<S extends { id: string; aliases?: string[] }>(rows: S[]): S[] {
  return rows.flatMap((row) => [row, ...(row.aliases ?? []).map((id) => ({ ...row, id }))]);
}

export function receiving(
  s: { track?: unknown; bridge?: boolean; lastFrame?: number },
  now: number,
) {
  return !!s.track && (!s.bridge || (s.lastFrame !== undefined && now - s.lastFrame < 3500));
}
