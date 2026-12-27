import { useEffect, useState } from "react";
import { Box, Ellipsis, Play, RotateCcw, Send, Sparkles } from "lucide-react";
import {
  getAgentEnabled,
  read,
  SceneError,
  sceneBase,
  sceneHeaders,
  runSimulator,
  setAgentEnabled,
} from "./api";
import { usePopover } from "./usePopover";
import { agentState, type AgentStatus } from "./agentStatus";
import { Busy, Failed, Offline } from "./Status";
import { RobotCard } from "./RobotCard";

const metrics = [
  ["psnr", "PSNR"],
  ["lpips", "LPIPS"],
  ["depthMm", "Depth (mm)"],
] as const;

function missing(error: unknown) {
  return error instanceof SceneError && error.status === 404;
}

export function AgentCard({ id }: { id: string }) {
  const base = sceneBase(id) + "/agent";
  const [status, setStatus] = useState<AgentStatus>();
  const [hasSwitch, setHasSwitch] = useState(false);
  const [busy, setBusy] = useState(false);
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const [text, setText] = useState("");
  const [error, setError] = useState(false);
  const [card, setCard] = useState<"Model" | "Robot">("Model");
  // Before the first status: still reading, or the read failed (it retries on its own).
  const [unreachable, setUnreachable] = useState(false);
  const [missingAgent, setMissingAgent] = useState(false);
  useEffect(() => {
    if (busy) return;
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
        setMissingAgent(true);
        return;
      }
      // A status without versions is no agent this view can show.
      setMissingAgent(agent.status === "fulfilled" && !Array.isArray(agent.value.versions));
      if (choice.status === "fulfilled") setHasSwitch(true);
      else if (missing(choice.reason)) setHasSwitch(false);

      setUnreachable(agent.status === "rejected");
      if (agent.status === "fulfilled" && Array.isArray(agent.value.versions)) {
        const agentEnabled =
          choice.status === "fulfilled" ? choice.value.enabled : agent.value.agentEnabled;
        setStatus({ ...agent.value, agentEnabled });
      }
      timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [base, id, busy]);

  async function change(request: () => Promise<void>) {
    setError(false);
    setBusy(true);
    try {
      await request();
      setOpen(false);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  function toggle(enabled: boolean) {
    return change(async () => {
      try {
        const choice = await setAgentEnabled(id, enabled, undefined, "web");
        setStatus((previous) => previous && { ...previous, agentEnabled: choice.enabled });
      } catch (error) {
        if (missing(error)) setHasSwitch(false);
        else throw error;
      }
    });
  }

  function build() {
    return change(async () => {
      const choice = await setAgentEnabled(id, true, undefined, "simulator");
      setStatus((previous) => previous && { ...previous, agentEnabled: choice.enabled });
      await runSimulator(id);
    });
  }

  function post(path: string, body?: object) {
    return change(async () => {
      const result = await fetch(base + path, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...sceneHeaders() },
        body: JSON.stringify(body),
      });
      if (!result.ok) throw new SceneError(result.status);
      if (path === "/tasks") setText("");
    });
  }
  if (!status && !missingAgent)
    return unreachable ? (
      <Offline className="model-agent agent-state" />
    ) : (
      <Busy label="Loading model" className="model-agent agent-state" />
    );
  if (!status) return null;
  const state = agentState(status);
  const versions = status.versions ?? [];
  const latest = versions.at(-1);
  const enabled = status.agentEnabled ?? true;
  const start = hasSwitch && !enabled;
  // B1: the modeling agent never runs on a place until the person says yes here.
  const ask = start && !latest;
  return (
    <>
      {/* A phone has room for one of the two cards; larger screens show both. */}
      <div className="segments card-tabs" role="group" aria-label="Card" data-card={card}>
        {(["Model", "Robot"] as const).map((name) => (
          <button key={name} aria-pressed={card === name} onClick={() => setCard(name)}>
            {name}
          </button>
        ))}
      </div>
      <section ref={ref} className="model-agent" aria-label="Model agent">
        <div className="agent-line">
          <Box />
          {state.label}
          {latest && <span>v{latest.version}</span>}
          {start && !ask && (
            <button className="primary" disabled={busy} onClick={() => void toggle(true)}>
              <Play />
              Start
            </button>
          )}
          {(hasSwitch || !!latest?.score || versions.length > 1 || !!status.steps?.length) && (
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
        {ask && (
          <div className="agent-ask">
            <p>AI builds a copy with separate objects.</p>
            <button className="primary" disabled={busy} onClick={() => void build()}>
              <Sparkles />
              Build
            </button>
          </div>
        )}
        {!!status.tasks?.length && <div>Queued · {status.tasks.length}</div>}
        {state.detail && <div className="agent-detail">{state.detail}</div>}
        {open && (
          <div className="versions">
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
            {status.steps?.slice(-4).map((step, i) => (
              <div key={i}>
                {step.action} {step.reason}
              </div>
            ))}
            {versions
              .slice(0, -1)
              .reverse()
              .map(({ version, score, restored }) => (
                <div key={version}>
                  <button disabled={busy} onClick={() => void post("/rollback/" + String(version))}>
                    <RotateCcw />
                    Restore v{version}
                  </button>
                  {restored && " ↶ " + String(restored)}
                  <div>
                    {score.psnr.toFixed(1)} dB · LPIPS {score.lpips.toFixed(3)} ·{" "}
                    {Math.round(score.depthMm)} mm
                  </div>
                </div>
              ))}
          </div>
        )}
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (text.trim()) void post("/tasks", { text: text.trim() });
          }}
        >
          <input
            aria-label="Nudge"
            placeholder="Ask for a change"
            maxLength={500}
            value={text}
            disabled={busy}
            onChange={(event) => setText(event.target.value)}
          />
          <button aria-label="Send nudge" title="Send nudge" disabled={!text.trim() || busy}>
            <Send />
          </button>
        </form>
        {error && <Failed />}
      </section>
      <RobotCard id={id} />
    </>
  );
}
