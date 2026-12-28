import type { join } from "../room";
import type { Axis } from "./axis";
import type { Lane } from "./lanes";
import type { Point } from "./Strip";
import { stamp } from "./times";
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
  lanes: Lane[];
  sensors: { id: string; name: string }[];
  point: Point;
}) {
  const picture = usePicture(session, t);
  const time = stamp(t, axis.at(t));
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
