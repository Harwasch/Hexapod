import { useEffect, useState } from "react";
import { Box, Ellipsis, Play, RotateCcw, Send } from "lucide-react";
import { getAgentEnabled, read, SceneError, sceneBase, sceneHeaders, setAgentEnabled } from "./api";
import { usePopover } from "./usePopover";
import { agentState, type AgentStatus } from "./agentStatus";

const metrics = [
  ["psnr", "PSNR"],
  ["lpips", "LPIPS"],
  ["depthMm", "Depth (mm)"],
] as const;

function missing(error: unknown) {
  return error instanceof SceneError && error.status === 404;
}

function disabled(error: unknown) {
  return error instanceof SceneError && error.status === 409 && error.code === "agent_disabled";
}

export function AgentCard({ id }: { id: string }) {
  const base = sceneBase(id) + "/agent";
  const [status, setStatus] = useState<AgentStatus>();
  const [hasSwitch, setHasSwitch] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const [text, setText] = useState("");
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    async function poll() {
      const [agent, choice] = await Promise.allSettled([
        read<AgentStatus>(base, signal),
        getAgentEnabled(id, signal),
      ]);
      if (signal.aborted) return;
      if (agent.status === "rejected" && missing(agent.reason)) {
        setStatus(undefined);
        return;
      }
      if (choice.status === "fulfilled" || disabled(choice.reason)) setHasSwitch(true);
      else if (missing(choice.reason)) setHasSwitch(false);

      if (
        (agent.status === "rejected" && disabled(agent.reason)) ||
        (choice.status === "rejected" && disabled(choice.reason))
      ) {
        showOff();
      } else if (agent.status === "fulfilled" && Array.isArray(agent.value.versions)) {
        const data = agent.value;
        const override = choice.status === "fulfilled" ? choice.value.enabled : undefined;
        const agentEnabled = override ?? data.agentEnabled ?? true;
        setStatus({ ...data, agentEnabled });
        if (!agentEnabled) setError(false);
      }
      timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [base, id, refresh]);

  function showOff() {
    setStatus((previous) => ({
      ...(previous ?? { tasks: [], steps: [], versions: [], completed: 0, reservedCents: 0 }),
      agentEnabled: false,
    }));
    setError(false);
  }

  async function change(request: () => Promise<void>) {
    setError(false);
    setBusy(true);
    try {
      await request();
      setOpen(false);
      setRefresh((n) => n + 1);
    } catch (error) {
      if (disabled(error)) showOff();
      else setError(true);
    } finally {
      setBusy(false);
    }
  }

  function toggle(enabled: boolean) {
    return change(async () => {
      try {
        const choice = await setAgentEnabled(id, enabled);
        setStatus((previous) => previous && { ...previous, agentEnabled: choice.enabled });
      } catch (error) {
        if (missing(error)) setHasSwitch(false);
        else throw error;
      }
    });
  }

  function post(path: string, body?: object) {
    return change(async () => {
      const result = await fetch(base + path, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...sceneHeaders() },
        body: JSON.stringify(body),
      });
      if (!result.ok) throw await SceneError.from(result);
      if (path === "/tasks") setText("");
    });
  }
  if (!status) return null;
  const state = agentState(status);
  const latest = status.versions.at(-1);
  const enabled = status.agentEnabled ?? true;
  const start = hasSwitch && (state.label === "Idle" || !enabled);
  return (
    <section ref={ref} className="model-agent" aria-label="Model agent">
      <div className="agent-line">
        <Box />
        {state.label}
        {start && (
          <button className="primary" disabled={busy} onClick={() => void toggle(true)}>
            <Play />
            Start
          </button>
        )}
        {(hasSwitch || status.versions.length > 1) && (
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
          {hasSwitch && (
            <button
              role="switch"
              aria-checked={enabled}
              disabled={busy}
              onClick={() => void toggle(!enabled)}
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
                    onClick={() => void post("/rollback/" + String(n))}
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
          if (text.trim()) void post("/tasks", { text: text.trim() });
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
