import type { Element, Snapshot } from "../store";

type Scan = NonNullable<Snapshot["scans"]>[number];

/** Scans drawn together: the place's own, or one that has not been lined up with it yet. */
export interface SceneChoice {
  /** The scene group; for the place's own scenes, the main one's. */
  key: string;
  aligned: boolean;
  /** When its newest scan began, epoch ms. */
  newest: number;
  sensors: ReadonlySet<string>;
}
export interface Shown {
  /** Empty while all of the place is drawn together. */
  choices: readonly SceneChoice[];
  current: string | null;
  /** Sensors whose surfaces and photos are not drawn. */
  hidden: ReadonlySet<string>;
}
/** What a person asked for. It lasts until another scan starts. */
export interface Asked {
  key: string;
  newest: number;
  /** Drawn over the place all the same, to line it up by hand. */
  over?: boolean;
}

export const NONE: ReadonlySet<string> = new Set();

/**
 * The sensor an element belongs to, as scene_history.publisher: mesh:<sensor>:…,
 * kf:<sensor>:…, real:<sensor>:… and tile:kf:<sensor>:…. Shared elements have none.
 */
export function publisher(id: string) {
  const [kind, second, third] = id.split(":");
  if (kind === "tile") return second === "kf" ? third : undefined;
  return kind === "mesh" || kind === "kf" || kind === "real" ? second : undefined;
}

const groupOf = (scan: Scan) => scan.sceneGroup ?? scan.id;
const older = (a: Scan, b: Scan) =>
  Date.parse(a.startedAt) - Date.parse(b.startedAt) || (a.id < b.id ? -1 : 1);

/**
 * A scan placed by compass and GPS alone can be metres and any turn off. Drawn over the
 * place it reads as a second, broken room, so such a scene is only ever drawn by itself.
 * Without a choice, the newest scan with something to see decides.
 */
export function shownScenes(
  scans: readonly Scan[],
  elements: readonly Element[],
  asked: Asked | null,
): Shown {
  const placed = scans
    .filter((s) => s.sensorId && s.result !== "pending" && s.result !== "unregistered")
    .sort(older);
  // place_graph.anchor_of: the oldest scan measured into the place frame.
  const anchor = placed.find((s) => s.placement === "locked") ?? placed[0];
  if (!anchor) return { choices: [], current: null, hidden: NONE };
  const main = groupOf(anchor);
  const loose = new Set(placed.filter((s) => s.placement === "approximate").map(groupOf));
  loose.delete(main);
  if (!loose.size) return { choices: [], current: main, hidden: NONE };
  const members = new Map<string, Scan[]>([[main, []]]);
  for (const scan of placed) {
    const key = loose.has(groupOf(scan)) ? groupOf(scan) : main;
    members.set(key, [...(members.get(key) ?? []), scan]);
  }
  const drawn = new Set(elements.map((e) => publisher(e.id)));
  const visible = (s: Scan) => !s.stoppedAt || drawn.has(s.sensorId ?? undefined);
  const choices = [...members]
    .filter(([key, list]) => key === main || list.some(visible))
    .map(([key, list]) => ({
      key,
      aligned: key === main,
      newest: Math.max(...list.map((s) => Date.parse(s.startedAt))),
      sensors: new Set(list.flatMap((s) => (s.sensorId ? [s.sensorId] : []))),
    }));
  const newest = placed.findLast(visible);
  const picked = choices.find((c) => c.key === asked?.key);
  const automatic = choices.find((c) => newest?.sensorId && c.sensors.has(newest.sensorId));
  const current = picked ?? automatic ?? choices.find((c) => c.aligned);
  const hidden = new Set(
    choices
      .filter((c) => c !== current && !(picked && asked?.over && c.aligned))
      .flatMap((c) => [...c.sensors]),
  );
  return { choices, current: current?.key ?? null, hidden: hidden.size ? hidden : NONE };
}

export const newestScan = (scans: readonly Scan[]) =>
  Math.max(0, ...scans.map((s) => Date.parse(s.startedAt)));
