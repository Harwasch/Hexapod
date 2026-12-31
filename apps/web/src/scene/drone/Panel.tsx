import { useRef } from "react";
import { Drone, Maximize2, SignalZero, X } from "lucide-react";
import { usePhoto } from "./usePhoto";
import type { join, Sensor } from "../room";
import type { Frame, Signal } from "./flight";
import "./drone.css";

const names = {
  grounded: "Grounded",
  takingOff: "Taking off",
  flying: "Flying",
  landing: "Landing",
  unknown: "Unknown",
};
const states = { stale: "Stale", lost: "Lost", waiting: "Waiting", ended: "Ended" };
export function Panel({
  compact,
  sensor,
  frame,
  session,
  signal,
}: {
  compact: boolean;
  sensor: Sensor;
  frame?: Frame;
  session: ReturnType<typeof join>;
  signal: Signal;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const version = frame?.class === "keyframe" ? frame.version : undefined;
  const state = frame?.drone;
  const leg = state?.leg;
  const picture = usePhoto(session, version, leg, state?.capturedMs);
  const fresh = signal === "live";
  const label = !fresh
    ? states[signal]
    : !state
      ? "Waiting"
      : state.tracking === "locked"
        ? names[state.flight]
        : state.tracking === "weak"
          ? "Weak"
          : "Searching";
  const percent = state?.batteryPercent;
  const image =
    picture && version !== undefined && picture.leg === leg && picture.version <= version
      ? picture.src
      : undefined;
  const delayed =
    image &&
    picture &&
    state &&
    picture.capturedMs !== undefined &&
    state.capturedMs - picture.capturedMs >= 3000;
  const tag = sensor.simulated && <small>Simulated</small>;
  const battery = (
    <span className="drone-battery">
      <i>{percent != null && <b style={{ width: String(percent) + "%" }} />}</i>
      {percent == null ? "—" : String(Math.round(percent)) + "%"}
    </span>
  );
  return (
    <article
      data-sensor={sensor.name}
      className="flight-panel"
      data-picture={compact || undefined}
      data-signal={delayed && fresh ? "stale" : signal}
    >
      <h3>
        <Drone />
        <span className="device-name">{sensor.name}</span>
        {tag}
      </h3>
      <div className="preview">
        {image ? <img src={image} alt={sensor.name} /> : <SignalZero />}
        <div className="drone-compact">
          {tag}
          {battery}
        </div>
        <button
          className="drone-expand"
          aria-label={"Enlarge " + sensor.name}
          onClick={() => dialog.current?.showModal()}
        >
          <Maximize2 />
        </button>
      </div>
      <div className="drone-readout">
        <strong role="status">{delayed && fresh ? "Stale" : label}</strong>
        {battery}
      </div>
      <dialog ref={dialog} aria-label={sensor.name}>
        {image ? <img src={image} alt={sensor.name} /> : <SignalZero />}
        <div className="drone-readout">
          <strong>{delayed && fresh ? "Stale" : label}</strong>
          {tag}
          {battery}
          <button aria-label="Close" onClick={() => dialog.current?.close()}>
            <X />
          </button>
        </div>
      </dialog>
    </article>
  );
}
