import type { join } from "../room";
import type { Axis } from "./axis";
import type { Recording } from "./recordings";
import type { Point } from "./useRuler";
import { exact } from "./scale";
import { usePicture } from "./usePicture";

/** What was there at the point under the mouse: the room, the time, and who saw it. */
export function Card({
  session,
  axis,
  lanes,
  sensors,
  point: { t, mark },
}: {
  session: ReturnType<typeof join>;
  axis: Axis;
  lanes: Recording[];
  sensors: { id: string; name: string }[];
  point: Point;
}) {
  const picture = usePicture(session, t);
  const time = exact(t, axis);
  const who = mark
    ? sensors.find((s) => s.id === mark.sensorId)?.name
    : lanes
        .filter((l) => l.spans.some((s) => s.start <= t && t <= s.end))
        .map((l) => l.name)
        .join(", ");
  return (
    <>
      {picture && <img src={picture} alt="" />}
      <div>
        <strong>{mark ? mark.text : time}</strong>
        {mark && <span>{time}</span>}
        {who && <span>{who}</span>}
      </div>
    </>
  );
}
