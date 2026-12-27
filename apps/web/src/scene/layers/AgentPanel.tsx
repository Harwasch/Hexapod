import { Box, Check, Eye, EyeOff, RotateCcw, RotateCw, Undo2, X } from "lucide-react";
import type { components } from "@twin/contracts";
import { provenance } from "../store";
import "./agent.css";

export type Entry = components["schemas"]["ElementRead"];
export interface Item {
  element: Entry;
}
const TURN = Math.PI / 12;

export function AgentPanel({
  active,
  live,
  close,
  editable = false,
  failed = false,
  hidden = [],
  turn,
  hide,
  show,
  undo,
  unsaved = 0,
  save,
  discard,
}: {
  active?: Item;
  live?: string;
  close: () => void;
  editable?: boolean;
  failed?: boolean;
  hidden?: Entry[];
  turn?: (radians: number) => void;
  hide?: () => void;
  show?: (id: string) => void;
  undo?: () => void;
  unsaved?: number;
  save?: () => void;
  discard?: () => void;
}) {
  const entry = active?.element;
  return (
    <>
      {entry && (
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
              <i
                style={{
                  background: provenance[entry.provenance] ?? "#8a8",
                }}
              />
              {entry.provenance}
            </span>
          </div>
          {live && <p className="agent-live">{live}</p>}
          {editable && (
            <div className="sim-tools" role="toolbar" aria-label="Object">
              <button
                aria-label="Turn left"
                title="Turn left (Shift+R)"
                onClick={() => turn?.(-TURN)}
              >
                <RotateCcw />
              </button>
              <button aria-label="Turn right" title="Turn right (R)" onClick={() => turn?.(TURN)}>
                <RotateCw />
              </button>
              <button aria-label="Hide" title="Hide (H)" onClick={hide}>
                <EyeOff />
              </button>
              <button aria-label="Undo" title="Undo (Ctrl+Z)" onClick={undo}>
                <Undo2 />
              </button>
            </div>
          )}
          {failed && (
            <p role="alert" className="sim-failed">
              Not saved
            </p>
          )}
        </section>
      )}
      {editable && unsaved > 0 && (
        <div className="sim-save" role="toolbar" aria-label="Changes">
          <b>{unsaved}</b>
          <button aria-label="Discard changes" title="Discard" onClick={discard}>
            <X />
          </button>
          <button className="primary" onClick={save}>
            <Check />
            Save
          </button>
        </div>
      )}
      {editable && hidden.length > 0 && (
        <details className="sim-hidden">
          <summary>
            <EyeOff /> {hidden.length}
          </summary>
          {hidden.map((e) => (
            <button key={e.id} aria-label={"Show " + e.class} onClick={() => show?.(e.id)}>
              <Eye />
              {e.class}
            </button>
          ))}
        </details>
      )}
    </>
  );
}
