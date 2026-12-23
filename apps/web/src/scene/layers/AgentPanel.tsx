import { useEffect, useState } from "react";
import type { Context } from "./layer";
import { Box, Check, Send, X } from "lucide-react";
import type { components } from "@twin/contracts";
import { provenance } from "../store";
import "./agent.css";

export type Entry = components["schemas"]["ElementRead"];
export interface Item {
  element: Entry;
}

export function AgentPanel({
  read,
  items,
  active,
  close,
}: {
  read: Context["read"];
  items: Item[];
  active?: Item;
  close: () => void;
}) {
  const entry = active?.element;
  return (
    <>
      <details className="agent-key">
        <summary>
          Agent
          {items.length ? (
            <b>
              <Check />
              {items.length}
            </b>
          ) : (
            <span role="status">Empty</span>
          )}
        </summary>
        <Activity read={read} />
      </details>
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
              <i style={{ background: provenance[entry.provenance] }} />
              {entry.provenance}
            </span>
          </div>
        </section>
      )}
    </>
  );
}

type Status = components["schemas"]["AgentStatus"];

function Activity({ read }: { read: Context["read"] }) {
  const [status, setStatus] = useState<Status>();
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (pending) return;
    let stopped = false;
    let timer: number;
    async function refresh() {
      try {
        const result = await read<Status>("/agent");
        if (!stopped) setStatus(result);
      } catch {
        if (!stopped) setStatus(undefined);
      } finally {
        if (!stopped) timer = window.setTimeout(() => void refresh(), 2000);
      }
    }
    void refresh();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [read, pending]);

  async function submit() {
    if (pending || !text.trim()) return;
    setPending(true);
    setFailed(false);
    try {
      setStatus(await read<Status>("/agent/tasks", { text: text.trim() }));
      setText("");
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  }

  return (
    <section aria-label="Agent activity">
      <ol aria-live="polite">
        {!status && <li>Offline</li>}
        {status?.steps?.slice(-4).map((step, i) => (
          <li key={i}>
            {step.action} {step.reason}
          </li>
        ))}
        {status?.versions
          ?.slice(-5)
          .reverse()
          .map(({ version, score, restored }) => (
            <li key={version}>
              <strong>v{version}</strong>
              {restored && " ↶ " + String(restored)} · {score.psnr.toFixed(1)} dB · LPIPS{" "}
              {score.lpips.toFixed(3)} · {Math.round(score.depthMm)} mm
            </li>
          ))}
        {!!status?.tasks?.length && <li>Queued · {status.tasks.length}</li>}
      </ol>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <input
          aria-label="Nudge"
          placeholder="Nudge"
          value={text}
          maxLength={500}
          disabled={pending}
          onChange={(e) => setText(e.target.value)}
        />
        <button aria-label="Queue nudge" disabled={pending || !text.trim()}>
          <Send />
        </button>
      </form>
      {failed && <small role="alert">Failed</small>}
    </section>
  );
}
