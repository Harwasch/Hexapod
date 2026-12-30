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

export function isCamera(kind?: string) {
  return !!kind && ["tapo", "browser", "camera", "rtsp", "onvif"].includes(kind.toLowerCase());
}

/** Tiles accept any named video feed. Camera setup stays specific to supported devices. */
export function isVideoSource(kind?: string) {
  return !!kind && kind.toLowerCase() !== "phone";
}

export function receiving(
  s: { track?: unknown; kind?: string; bridge?: boolean; lastFrame?: number; lastDecoded?: number },
  now: number,
) {
  if (!s.track) return false;
  if (isVideoSource(s.kind)) {
    if (s.lastDecoded === undefined || now - s.lastDecoded >= 3500) return false;
    // Generic video-only publishers have no capture notices.
    if (!s.bridge && s.kind !== "browser" && s.lastFrame === undefined) return true;
  }
  return (
    (!s.bridge && !isVideoSource(s.kind)) ||
    (s.lastFrame !== undefined && now - s.lastFrame < 3500 && s.lastFrame <= now)
  );
}
