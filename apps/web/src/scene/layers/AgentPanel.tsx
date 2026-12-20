import { Box, Check, X } from "lucide-react";
import type { components } from "@twin/contracts";
import { provenance } from "../store";
import "./agent.css";

export type Instance = components["schemas"]["ObjectInstance"];
export type Entry = components["schemas"]["ElementRead"];
export interface Item {
  element: Entry;
  instance?: Instance;
}

export function AgentPanel({
  items,
  active,
  close,
}: {
  items: Item[];
  active?: Item;
  close: () => void;
}) {
  const record = active?.instance;
  const entry = active?.element;
  const count = items.filter((x) => x.instance).length;
  return (
    <>
      <div className="agent-key">
        {Object.entries(provenance).map(([tag, color]) => (
          <span key={tag}>
            <i style={{ background: color }} />
            {tag}
          </span>
        ))}
        <b>
          <Check />
          {count}
        </b>
      </div>
      {entry && (
        <section aria-label="Object inspector" className="agent-card">
          <h3>
            <Box />
            {entry.class}
            <b>v{record?.version ?? entry.version}</b>
            <button aria-label="Close inspector" onClick={close}>
              <X />
            </button>
          </h3>
          <div className="agent-meta">
            <span title={entry.id}>#{entry.id.slice(6, 14)}</span>
            <span>
              <i style={{ background: provenance[entry.provenance] }} />
              {entry.provenance}
            </span>
            {record?.simulated && <small>Simulated</small>}
          </div>
          {record && (
            <>
              <div className="agent-photos">
                {record.evidence.slice(0, 4).map((e) => (
                  <img
                    key={e.frame}
                    src={"data:image/jpeg;base64," + e.jpeg}
                    alt={e.frame}
                    title={e.frame}
                  />
                ))}
              </div>
              <div className="agent-score">
                Score
                <meter min={0} max={1} value={record.score} />
                {(record.score * 100).toFixed(1)}%
              </div>
            </>
          )}
        </section>
      )}
    </>
  );
}
