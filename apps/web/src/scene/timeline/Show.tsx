import { SlidersHorizontal } from "lucide-react";
import { usePopover } from "../usePopover";
import { DeviceIcon, MarkIcon } from "./icons";
import type { Lane } from "./lanes";
import { ROWS, type Mark, type Row } from "./marks";

/** Choose what the line shows. */
export function Show({
  lanes,
  rows,
  marks,
  hidden,
  show,
}: {
  lanes: Lane[];
  rows: Row[];
  marks: Mark[];
  hidden: ReadonlySet<string>;
  show: (id: string, on: boolean) => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const items = [
    ...rows.map((r) => ({
      id: r,
      name: ROWS[r].name,
      icon: <MarkIcon icon={ROWS[r].icon} />,
      count: marks.filter((m) => m.row === r).length,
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
        title="What the line shows"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <SlidersHorizontal />
      </button>
      {open && (
        <div className="line-menu" role="group" aria-label="What the line shows">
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
