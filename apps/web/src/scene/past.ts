import type { components } from "@twin/contracts";
import type { Snapshot } from "./store";

export type History = components["schemas"]["History"];

interface Stretch {
  from: number;
  to: number;
  data: History;
}

/** Stretches kept, newest use last. */
const KEPT = 4;
/** Playback reads the next stretch this long before it runs out of this one. */
export const AHEAD_MS = 20_000;

/**
 * The parts of a place's history already read. Moving through time inside a stretch asks the
 * server for nothing; `load` reads the stretch around an instant no stretch covers.
 */
export function past(fetch: (at: number) => Promise<History>) {
  let stretches: Stretch[] = [];
  let reading: { at: number; promise: Promise<Stretch> } | undefined;
  let epoch = 0;
  function find(t: number) {
    const hit = stretches.find((s) => s.from <= t && t <= s.to);
    if (hit) stretches = [...stretches.filter((s) => s !== hit), hit];
    return hit?.data;
  }
  function read(t: number) {
    const mine = epoch;
    const promise = fetch(t).then((data) => {
      const stretch = {
        from: data.start ? Date.parse(data.start) : -Infinity,
        to: Date.parse(data.end),
        data,
      };
      // Read before a delete or a correction: right for nobody.
      if (mine === epoch) stretches = [...stretches, stretch].slice(-KEPT);
      return stretch;
    });
    const mark = { at: t, promise };
    reading = mark;
    const done = () => {
      if (reading === mark) reading = undefined;
    };
    promise.then(done, done);
    return promise;
  }
  async function load(t: number): Promise<History> {
    // The read in flight often covers this instant too: scrubbing asks many times a second.
    const known = find(t);
    if (known) return known;
    const running = reading;
    if (running) {
      await running.promise.catch(() => undefined);
      const hit = find(t);
      if (hit) return hit;
    }
    const other = reading;
    if (other && other !== running) return load(t);
    return (await read(t)).data;
  }
  return {
    find,
    load,
    /** Read what playback at `t` is about to need. */
    ahead(t: number, now = Date.now()) {
      const next = Math.min(t + AHEAD_MS, now);
      if (!reading && find(t) && !find(next)) {
        const end = stretches.at(-1)?.to ?? t;
        // Near the live head there is nothing more to read yet.
        if (now - end > AHEAD_MS) read(end + 1).catch(() => undefined);
      }
    },
    clear() {
      epoch++;
      stretches = [];
      reading = undefined;
    },
  };
}

/** The place at `t`, from a stretch of history and the head this viewer already holds. */
export function snapshotAt(
  history: History,
  t: number,
  scene: Snapshot["scene"],
  head: { scans: NonNullable<Snapshot["scans"]>; events: Snapshot["events"] },
): Snapshot {
  const by = (time: string | null | undefined) => !!time && Date.parse(time) <= t;
  return {
    scene,
    elements: history.elements,
    events: head.events.filter((event) => by(event.time)),
    scans: head.scans
      .filter((scan) => by(scan.startedAt))
      .map((scan) =>
        by(scan.stoppedAt) ? scan : { ...scan, stoppedAt: null, quality: null, buildJobId: null },
      ),
    sensors: history.sensors
      .filter((s) => by(s.registeredAt) && !by(s.retiredAt))
      .map((s) => ({
        ...s,
        calibration: s.calibrations.findLast((c) => by(c.createdAt)) ?? null,
      })),
  };
}
