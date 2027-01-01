import { useEffect, useMemo, useState } from "react";
import type { Vector3 } from "three";
import { createPortal } from "react-dom";
import type { join } from "../room";
import type { Flight } from "./flight";
import type { framing } from "./framing";
import { Areas } from "./MissionAreas";
import { place } from "./areas";
import { usePhoto } from "../usePhoto";
import { Question, Receipt } from "./Question";
import { watch, type Board } from "./watch";

/** Only a sensor with an authenticated flight log reaches here. A guest
 * room and the timeline use neither the owner transport nor its overlays. */
export function Mission({
  scene,
  host,
  session,
  fit,
  position,
  flight,
  simulated,
  time,
}: {
  scene: string;
  host: HTMLElement;
  session: ReturnType<typeof join>;
  fit: ReturnType<typeof framing>;
  position: Vector3;
  flight: Flight;
  simulated: boolean;
  /** Left for scanning, while the drone says so. */
  time?: string;
}) {
  const [shown, setShown] = useState<string>();
  const [board, setBoard] = useState<Board>();
  const scan = session.state.store.getState().scans.find((s) => s.sensorId === flight.id);
  const id = scan?.id;
  useEffect(() => {
    if (id) return watch(scene, id, flight, setBoard);
  }, [scene, id, flight]);
  const zones = board?.zones;
  const pose = scan?.pose.join(",");
  const rows = useMemo(
    () => (pose && zones ? place(zones, pose.split(",").map(Number)) : []),
    [zones, pose],
  );
  const q = board?.question;
  const picture = usePhoto(session, q?.version, flight.latest?.drone.leg);
  if (!board || board.scan !== id || !rows.length)
    return simulated || time
      ? createPortal(
          <div className="scan-status flight-progress">
            {simulated && (time ? <small>Simulated</small> : "Simulated")}
            {time}
          </div>,
          host,
        )
      : null;
  const completed = board.zones.filter((a) => a.kind === "done").length;
  const total = completed + board.zones.filter((a) => a.kind === "scan").length;
  const done = completed === total && flight.landed && board.leg === flight.latest?.drone.leg;
  const count = `${completed} of ${total} ${total === 1 ? "area" : "areas"}`;
  return createPortal(
    <>
      {(total > 0 || simulated || time) && (
        <div className="scan-status flight-progress" role="status">
          {simulated && <small>Simulated</small>}
          {total > 0 && (done ? "Done" : count)}
          {time && <span>{time}</span>}
          {total > 0 && (
            <span className="scan-meter" aria-hidden>
              <i style={{ transform: `scaleX(${completed / total})` }} />
            </span>
          )}
        </div>
      )}
      <Areas
        position={position}
        rows={rows}
        session={session}
        fit={fit}
        lit={q?.area.id}
        onView={setShown}
      />
      {q ? (
        <Question
          key={q.id}
          {...q}
          status={q.status ?? (picture?.version === q.version ? undefined : "Picture unavailable")}
          picture={picture?.version === q.version ? picture.src : undefined}
          simulated={simulated}
          refocus={shown === q.area.id ? undefined : () => fit.reset()}
        />
      ) : board.receipt ? (
        <Receipt {...board.receipt} />
      ) : board.status ? (
        <div className="mission-receipt" role="status">
          {board.status}
        </div>
      ) : null}
    </>,
    host,
  );
}
