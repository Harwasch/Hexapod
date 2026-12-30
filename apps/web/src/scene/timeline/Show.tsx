import { ArrowDown, ArrowUp, BellOff, Ellipsis } from "lucide-react";
import { useState } from "react";
import { usePopover } from "../usePopover";
import { AlertRows } from "./AlertRows";
import type { Alerts } from "./alerts";
import { MarkIcon } from "./icons";
import type { Mark } from "./marks";
import type { Row } from "./rows";
import { clock, day } from "./times";

export function EventList({
  events,
  pick,
  sensors = [],
}: {
  sensors?: { id: string; name: string }[];
  events: Mark[];
  pick: (m: Mark) => void;
}) {
  return (
    <>
      {events.map((m) => (
        <button key={m.id} aria-label={"Jump to " + m.text} onClick={() => pick(m)}>
          <MarkIcon icon={m.icon} />
          <b>
            {[m.text, sensors.find((s) => s.id === m.sensorId)?.name].filter(Boolean).join(" · ")}
          </b>
          <em>
            {day(m.t)} {clock(m.t, true)}
          </em>
        </button>
      ))}
    </>
  );
}

type Page = "rows" | "alerts" | "more" | "events";
export function Show({
  rows,
  move,
  alerts,
  marks,
  events,
  pick,
  hidden,
  show,
  fit,
}: {
  rows: Row[];
  move: (id: string, dir: number) => void;
  alerts: Alerts;
  marks: Mark[];
  events: Mark[];
  pick: (m: Mark) => void;
  hidden: ReadonlySet<string>;
  show: (id: string, on: boolean) => void;
  fit: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const [page, setPage] = useState<Page>("rows");
  const paused =
    alerts.pausedUntil !== null && alerts.list.length > 0
      ? "Alerts paused until " + clock(alerts.pausedUntil)
      : undefined;
  const available = alerts.available || alerts.list.length > 0;
  const toggle = (value: Page) => {
    setOpen(!open || page !== value);
    setPage(value);
  };
  const badge = paused && (
    <i role="img" aria-label={paused}>
      <BellOff />
    </i>
  );
  const titles = {
    rows: "Rows",
    alerts: "Tell me when…",
    events: "Events",
    more: "More time controls",
  };
  const button = (p: Page) => (
    <button
      key={p}
      className={"time-" + p}
      aria-expanded={open && page === p}
      aria-label={p === "rows" ? "What the line shows" : titles[p]}
      title={titles[p]}
      onClick={() => toggle(p)}
    >
      {p === "more" ? <Ellipsis /> : titles[p]}
      {(p === "alerts" || p === "more") && badge}
    </button>
  );
  const reset = (
    <button
      className="fit"
      onClick={() => {
        fit();
        setOpen(false);
      }}
    >
      Fit
    </button>
  );
  return (
    <div className="line-show" ref={ref}>
      {button("rows")}
      {reset}
      {available && button("alerts")}
      {button("more")}
      {open && (
        <div className="line-menu" role="group" aria-label="What the line shows">
          {page === "more" && (
            <>
              {button("rows")}
              {reset}
              {available && button("alerts")}
            </>
          )}
          {page === "alerts" && (
            <AlertRows alerts={alerts} marks={marks} hidden={hidden} show={show} />
          )}
          {page === "rows" && (
            <>
              {events.length > 0 && button("events")}
              {rows.map(({ id, name, events }, i) => (
                <div className="row-choice" key={id}>
                  <button
                    role="switch"
                    aria-label={name}
                    aria-checked={!hidden.has(id)}
                    onClick={() => show(id, hidden.has(id))}
                  >
                    <b>{name}</b>
                    {events.length > 0 && <em>{events.length}</em>}
                    <span />
                  </button>
                  {i > 0 && (
                    <button aria-label={"Move " + name + " up"} onClick={() => move(id, -1)}>
                      <ArrowUp />
                    </button>
                  )}
                  {i + 1 < rows.length && (
                    <button aria-label={"Move " + name + " down"} onClick={() => move(id, 1)}>
                      <ArrowDown />
                    </button>
                  )}
                </div>
              ))}
            </>
          )}
          {page === "events" && (
            <EventList
              events={events}
              pick={(m) => {
                setOpen(false);
                pick(m);
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}
