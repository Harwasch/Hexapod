import { useEffect, useState } from "react";
import { Box, Ellipsis, Play, RotateCcw, Send } from "lucide-react";
import { sceneBase, sceneHeaders } from "./api";
import { usePopover } from "./usePopover";
import { agentState, type AgentStatus } from "./agentStatus";

const metrics = [
  ["psnr", "PSNR"],
  ["lpips", "LPIPS"],
  ["depthMm", "Depth (mm)"],
] as const;

export function AgentCard({ id }: { id: string }) {
  const base = sceneBase(id) + "/agent";
  const [status, setStatus] = useState<AgentStatus>();
  const [enabled, setEnabled] = useState<boolean>();
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const [text, setText] = useState("");
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const options = {
      signal: controller.signal,
      headers: sceneHeaders(),
      cache: "no-store",
    } as const;
    let timer: number | undefined;
    async function poll() {
      try {
        const result = await fetch(base, options);
        if (result.status === 404) {
          setStatus(undefined);
          return;
        }
        if (!result.ok) throw Error();
        const data = (await result.json()) as AgentStatus;
        if (controller.signal.aborted || !Array.isArray(data.versions)) return;
        setStatus(data);
        const choice = await fetch(base + "/enabled", options);
        if (choice.status === 404) setEnabled(undefined);
        if (choice.ok) {
          const value = (await choice.json()) as { enabled: boolean };
          if (!controller.signal.aborted) setEnabled(value.enabled ?? true);
        }
      } catch {
        // The agent may be unavailable while the rest of the place is live.
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [base, refresh]);
  async function change(path: string, body?: object) {
    setError(false);
    setBusy(true);
    try {
      const result = await fetch(base + path, {
        method: path === "/enabled" ? "PUT" : "POST",
        headers: { "Content-Type": "application/json", ...sceneHeaders() },
        body: JSON.stringify(body),
      });
      if (!result.ok) throw Error();
      if (path === "/tasks") setText("");
      setOpen(false);
      setRefresh((n) => n + 1);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  if (!status) return null;
  const state = agentState(status);
  const latest = status.versions.at(-1);
  const start = state.label === "Idle" || enabled === false;
  return (
    <section ref={ref} className="model-agent" aria-label="Model agent">
      <div className="agent-line">
        <Box />
        {state.label}
        {start && (
          <button
            className="primary"
            disabled={busy}
            onClick={() => void change("/enabled", { enabled: true })}
          >
            <Play />
            Start
          </button>
        )}
        {(enabled !== undefined || status.versions.length > 1) && (
          <button
            aria-label="Model menu"
            title="Model menu"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            <Ellipsis />
          </button>
        )}
      </div>
      {state.detail && <div className="agent-detail">{state.detail}</div>}
      {open && (
        <div className="versions">
          {enabled !== undefined && (
            <button
              role="switch"
              aria-checked={enabled}
              disabled={busy}
              onClick={() => void change("/enabled", { enabled: !enabled })}
            >
              Enabled <span />
            </button>
          )}
          {status.versions
            .slice(0, -1)
            .reverse()
            .map((version) => version.n ?? version.version)
            .map(
              (n) =>
                n != null && (
                  <button
                    key={n}
                    disabled={busy}
                    onClick={() => void change("/rollback/" + String(n))}
                  >
                    <RotateCcw />
                    Restore v{n}
                  </button>
                ),
            )}
        </div>
      )}
      {latest?.score && (
        <dl>
          {metrics.map(([key, label]) => {
            const score = latest.score?.[key];
            const before = latest.before?.[key];
            return score == null ? null : (
              <div key={key}>
                <dt>{label}</dt>
                <dd>
                  {before != null && <span>{before} → </span>}
                  {score}
                </dd>
              </div>
            );
          })}
        </dl>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim()) void change("/tasks", { text: text.trim() });
        }}
      >
        <input
          aria-label="Nudge"
          placeholder="Nudge"
          value={text}
          disabled={busy}
          onChange={(event) => setText(event.target.value)}
        />
        <button aria-label="Send nudge" title="Send nudge" disabled={!text.trim() || busy}>
          <Send />
        </button>
      </form>
      {error && <span role="alert">Retry</span>}
    </section>
  );
}
