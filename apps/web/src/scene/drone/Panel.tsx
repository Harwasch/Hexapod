import { useEffect, useRef, useState } from "react";
import { Drone, Maximize2, SignalZero, X } from "lucide-react";
import { keyframe } from "../layers/patch";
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
  const [picture, setPicture] = useState<{ src: string; version: number; leg: number }>();
  const version = frame?.class === "keyframe" ? frame.version : undefined;
  const state = frame?.drone;
  const leg = state?.leg;
  useEffect(() => {
    if (version === undefined || leg === undefined) return;
    const controller = new AbortController();

    void session
      .photo(version, controller.signal, 0)
      .then(async (data) => {
        if (controller.signal.aborted) return;
        const { jpeg } = keyframe(data);
        const src = URL.createObjectURL(new Blob([jpeg], { type: "image/jpeg" }));
        const next = new Image();
        next.src = src;
        try {
          await next.decode();
          if (!controller.signal.aborted) {
            setPicture({ src, version, leg });
            return;
          }
        } catch {
          // Drop a corrupt or superseded picture.
        }
        URL.revokeObjectURL(src);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [session, version, leg]);
  useEffect(
    () => () => {
      if (picture) URL.revokeObjectURL(picture.src);
    },
    [picture],
  );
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
    picture &&
    version !== undefined &&
    picture.leg === leg &&
    (picture.version === version || (fresh && picture.version === version - 1))
      ? picture.src
      : undefined;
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
      data-signal={signal}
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
        <strong role="status">{label}</strong>
        {battery}
      </div>
      <dialog ref={dialog} aria-label={sensor.name}>
        {image ? <img src={image} alt={sensor.name} /> : <SignalZero />}
        <div className="drone-readout">
          <strong>{label}</strong>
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
