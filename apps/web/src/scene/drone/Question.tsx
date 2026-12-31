import { BatteryMedium, Check, Send, Timer } from "lucide-react";
import { useState } from "react";
import { uncertainty, type Zone } from "./areas";

import { labels, type Choice } from "./decision";
function Footprint({ area }: { area: Zone }) {
  const xs = area.outline.map((p) => Number(p[0])),
    zs = area.outline.map((p) => Number(p[1]));
  const x = Math.min(...xs),
    z = Math.min(...zs);
  const w = Math.max(...xs) - x,
    h = Math.max(...zs) - z;
  return (
    <svg
      className="mission-shape"
      viewBox={[x, z, w, h].join(" ")}
      aria-label={area.name}
      role="img"
    >
      <polygon
        points={area.outline.map((p) => p.join(",")).join(" ")}
        stroke="currentColor"
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
        fill="currentColor"
        fillOpacity=".23"
      />
    </svg>
  );
}

export function Question({
  area,
  picture,
  simulated,
  cost,
  seconds,
  status,
  answer,
  refocus,
}: {
  area: Zone;
  picture?: string;
  simulated: boolean;
  cost: number;
  seconds: number;
  status?: string;
  refocus?: () => void;
  answer: (choice: Choice) => void;
}) {
  const [open, setOpen] = useState(false);
  const disabled = !!status || seconds <= 0;
  return (
    <section
      className="mission-question"
      aria-label="Scan this area too?"
      data-disabled={disabled || undefined}
    >
      <div className="mission-summary">
        {picture && (
          <div className="mission-photo">
            <img src={picture} alt="" />
            {simulated && <small>Simulated</small>}
          </div>
        )}
        <div>
          <div className="mission-title">Scan this area too?</div>
          <div className="mission-name">
            <bdi>{area.name}</bdi>
            {!picture && simulated && <small>Simulated</small>}
          </div>
          <div className="mission-numbers">
            <span aria-label="Battery cost">
              <BatteryMedium />−{Math.ceil(cost)}%
            </span>
            <span role="timer">
              <Timer />
              {seconds}s
            </span>
          </div>
        </div>
        <button
          type="button"
          className="mission-outline"
          aria-label="Outline"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Footprint area={area} />
          Outline
        </button>
      </div>
      {open && (
        <div className="mission-bounds">
          <span>{uncertainty(area.error)}</span>
          {area.floor != null && area.ceiling != null && (
            <span>
              {area.floor}–{area.ceiling} m
            </span>
          )}
        </div>
      )}
      <div className="mission-actions">
        {(["notNow", "scan", "dontAsk"] as const).map((choice) => (
          <button
            type="button"
            key={choice}
            className={choice === "dontAsk" ? undefined : "mission-answer"}
            disabled={disabled}
            onClick={() => (choice === "scan" && refocus ? refocus() : answer(choice))}
          >
            {choice === "scan" && refocus ? "Show area" : labels[choice]}
          </button>
        ))}
      </div>
      {disabled && (
        <div className="mission-note" role="status">
          {status ?? "Expired"}
        </div>
      )}
    </section>
  );
}

export function Receipt({
  choice,
  phoneDecided,
  status,
}: {
  choice: Choice;
  phoneDecided: boolean;
  status?: string;
}) {
  return (
    <div role="status" className="mission-receipt">
      {phoneDecided ? <Check color="var(--live)" /> : <Send />}
      {phoneDecided ? "Phone decided" : "Sent"} · {labels[choice]}
      {status && ` · ${status}`}
    </div>
  );
}
