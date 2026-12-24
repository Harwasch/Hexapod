import { Box, X } from "lucide-react";
import type { components } from "@twin/contracts";
import { provenance } from "../store";
import "./agent.css";

export type Entry = components["schemas"]["ElementRead"];
export interface Item {
  element: Entry;
}

export function AgentPanel({ active, close }: { active?: Item; close: () => void }) {
  const entry = active?.element;
  if (!entry) return null;
  return (
    <section aria-label="Object inspector" className="agent-card">
      <h3>
        <Box />
        {entry.class}
        <b>v{entry.version}</b>
        <button aria-label="Close inspector" onClick={close}>
          <X />
        </button>
      </h3>
      <div className="agent-meta">
        <span title={entry.id}>#{entry.id.slice("agent:model:".length)}</span>
        <span>
          <i style={{ background: provenance[entry.provenance] }} />
          {entry.provenance}
        </span>
      </div>
    </section>
  );
}
