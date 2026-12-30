import { Scan } from "lucide-react";
import { useState, type ReactNode } from "react";
import { clock, day } from "../timeline/times";
import type { Snapshot } from "../store";
import type { Mark } from "../timeline/marks";
import { Compare, type Pins } from "./Compare";
import type { join } from "../room";
import type { Section } from "./Expert";

type Scan = NonNullable<Snapshot["scans"]>[number];
function elapsed(scan: Scan) {
  const seconds = Math.round(
    (Date.parse(scan.stoppedAt ?? scan.startedAt) - Date.parse(scan.startedAt)) / 1000,
  );
  return seconds < 60
    ? String(seconds) + " s"
    : [String(Math.floor(seconds / 60)) + " min", seconds % 60 ? String(seconds % 60) + " s" : ""]
        .join(" ")
        .trim();
}
export function HistoryTools({
  pins,
  session,
  section,
  simulator,
  scans,
  at,
  events,
  seek,
  options,
  children,
  open,
}: {
  session: ReturnType<typeof join>;
  pins: Pins;
  section: Section;
  simulator: boolean;
  scans: Scan[];
  at: number;
  events: Mark[];
  seek: (t: number | null, m?: Mark) => void;
  options: (s: Scan) => ReactNode;
  children: ReactNode;
  open: () => void;
}) {
  const [id, set] = useState("");
  if (section === "Events") return <>{children}</>;
  if (section === "Time")
    return (
      <Compare
        key={String(simulator)}
        pins={pins}
        session={session}
        dates={
          simulator
            ? []
            : [
                ...new Set(scans.flatMap((s) => (s.stoppedAt ? [Date.parse(s.stoppedAt)] : []))),
              ].sort((a, b) => a - b)
        }
      >
        <div className="tool-read">
          {day(at)}, {clock(at, true)}
        </div>
        <button onClick={open}>Timeline</button>
        <button onClick={() => seek(null)}>Now</button>
        {(["Previous", "Next"] as const).map((label) => {
          const m =
            label === "Previous" ? events.findLast((m) => m.t < at) : events.find((m) => m.t > at);
          return (
            m && (
              <button key={label} onClick={() => seek(m.t, m)}>
                {label} event
              </button>
            )
          );
        })}
      </Compare>
    );
  if (section !== "Scan") return null;
  const scan =
    scans.find((s) => s.id === id) ??
    scans.findLast((s) => Date.parse(s.startedAt) <= at) ??
    scans.at(-1);
  if (!scan) return <button onClick={open}>Timeline</button>;
  return (
    <>
      <label className="tool-read">
        Date
        <select
          aria-label="Scan date"
          value={scan.id}
          onChange={(event) => {
            const s = scans.find((s) => s.id === event.target.value);
            if (s) {
              set(s.id);
              seek(Date.parse(s.stoppedAt ?? s.startedAt));
            }
          }}
        >
          {scans.map((s) => {
            const t = Date.parse(s.startedAt);
            return (
              <option key={s.id} value={s.id}>
                {day(t)}, {clock(t)}
              </option>
            );
          })}
        </select>
      </label>
      {scan.stoppedAt && (
        <div className="tool-read">
          Duration <span>{elapsed(scan)}</span>
        </div>
      )}
      <button onClick={() => seek(Date.parse(scan.stoppedAt ?? scan.startedAt))}>
        <Scan /> Show scan
      </button>
      {scan.stoppedAt && options(scan)}
    </>
  );
}
