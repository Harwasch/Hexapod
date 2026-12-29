import { BellOff, SlidersHorizontal } from "lucide-react";
import { usePopover } from "../usePopover";
import { AlertRows } from "./AlertRows";
import type { Alerts } from "./alerts";
import { DeviceIcon, MarkIcon } from "./icons";
import type { Lane } from "./lanes";
import { rowsOf, type Mark } from "./marks";
import { clock } from "./times";

/** Choose what the line shows. */
export function Show({
  lanes,
  alerts,
  marks,
  hidden,
  show,
}: {
  lanes: Lane[];
  alerts: Alerts;
  marks: Mark[];
  hidden: ReadonlySet<string>;
  show: (id: string, on: boolean) => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const paused =
    alerts.pausedUntil !== null && alerts.list.length > 0
      ? "Alerts paused until " + clock(alerts.pausedUntil)
      : undefined;
  const items = [
    ...rowsOf(marks, []).map((r) => ({
      id: r.id,
      name: r.name,
      icon: <MarkIcon icon={r.icon} />,
      count: marks.filter((m) => m.row === r.id).length,
    })),
    ...lanes.map((l) => ({
      id: l.id,
      name: l.name,
      icon: <DeviceIcon phone={l.phone} tint={l.tint} />,
      count: null,
    })),
  ];
  return (
    <div className="line-show" ref={ref}>
      <button
        aria-label="What the line shows"
        title={paused ?? "What the line shows"}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <SlidersHorizontal />
        {paused && (
          <i role="img" aria-label={paused}>
            <BellOff />
          </i>
        )}
      </button>
      {open && (
        <div className="line-menu" role="group" aria-label="What the line shows">
          <AlertRows alerts={alerts} marks={marks} hidden={hidden} show={show} />
          {items.map((item) => {
            const on = !hidden.has(item.id);
            return (
              <button
                key={item.id}
                role="switch"
                aria-checked={on}
                aria-label={item.name}
                onClick={() => show(item.id, !on)}
              >
                {item.icon}
                <b>{item.name}</b>
                {item.count !== null && <em>{item.count}</em>}
                <span />
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
