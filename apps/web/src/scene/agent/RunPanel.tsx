import { useRef, useState, type ReactNode } from "react";
import { Box, ChevronRight, Ellipsis, ExternalLink, Play, Square } from "lucide-react";
import { RobotCard } from "../RobotCard";
import { Busy, Failed, Offline, Spinner } from "../Status";
import { usePopover } from "../usePopover";
import { Computer } from "./Computer";
import {
  fact,
  live,
  reason,
  routes,
  states,
  wording,
  type Option,
  type Client,
  type Version,
} from "./runs";
import { useRuns } from "./useRuns";
import "./panel.css";

const currency = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

const metrics = [
  ["psnr", "PSNR"],
  ["lpips", "LPIPS"],
  ["depthMm", "Depth (mm)"],
] as const;

function Versions({ versions }: { versions: Version[] }) {
  if (!versions.length) return null;
  return (
    <details className="agent-history">
      <summary>Versions · {versions.length}</summary>
      {versions
        .slice()
        .reverse()
        .map(({ version, before, score }) => (
          <div key={version}>
            <strong>v{version}</strong>
            <dl>
              {metrics.map(([field, label]) => (
                <div key={field}>
                  <dt>{label}</dt>
                  <dd>
                    <span className="agent-sr">Before </span>
                    <span>{before[field]}</span>
                    <span aria-hidden> → </span>
                    <span className="agent-sr"> After </span>
                    {score[field]}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
    </details>
  );
}

export function RunPanel({ id, children }: { id: string; children: ReactNode }) {
  const { model, offline, refresh, busy, error, build, stop, disable, openTerminal, dismiss } =
    useRuns(id);
  const [selection, setSelection] = useState<{ option: Option; client?: Client }>();
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const heading = useRef<HTMLDivElement>(null);
  if (!model)
    return offline ? (
      <Offline className="model-agent agent-state" onRetry={refresh} />
    ) : (
      <Busy className="model-agent agent-state" label="Loading model" />
    );
  const { choices, run, versions, setup } = model;
  if (!choices.length) return children;
  const active = live(run);
  const resume =
    run?.status === "paused" ? choices.find((choice) => choice.route === run.route) : undefined;

  function choose(option?: Option, client?: Client) {
    heading.current?.focus();
    setOpen(false);
    if (option?.consented && (option.route !== "computer" || client)) {
      setSelection(undefined);
      build(option, client);
    } else setSelection(option ? { option, client } : undefined);
  }

  function allowed(option: Option) {
    return option.available && (option.consented || !!wording(option));
  }

  const selected = selection?.option;
  const title = selected
    ? routes[selected.route]
    : run
      ? states[run.status]
      : "Where should it run?";
  return (
    <>
      <section ref={ref} className="model-agent agent-runs" aria-label="Model agent">
        <div className="agent-line">
          <Box />
          <div role="status" tabIndex={-1} ref={heading}>
            {title}
          </div>
          {busy && <Spinner />}
          {selected ? (
            <button onClick={() => choose()}>Back</button>
          ) : active && run ? (
            <button
              disabled={busy}
              onClick={() => {
                heading.current?.focus();
                stop(run);
              }}
            >
              <Square /> Stop
            </button>
          ) : (
            model.enabled && (
              <button
                disabled={busy}
                aria-label="Model menu"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
              >
                <Ellipsis />
              </button>
            )
          )}
        </div>
        {open && model.enabled && !active && (
          <div className="versions">
            <button
              role="switch"
              aria-checked="true"
              disabled={busy}
              onClick={() => {
                setOpen(false);
                disable();
              }}
            >
              Enabled <span />
            </button>
          </div>
        )}
        {selected ? (
          <div className="agent-ask">
            {selected.route === "computer" && !selection.client ? (
              <>
                <button onClick={() => choose(selected, "claude")}>Claude Code</button>
                <button onClick={() => choose(selected, "codex")}>Codex</button>
              </>
            ) : (
              <>
                <p id="agent-consent">{wording(selected)}</p>
                <button
                  className="primary"
                  aria-describedby="agent-consent"
                  disabled={busy}
                  onClick={() => {
                    heading.current?.focus();
                    setSelection(undefined);
                    build(selected, selection.client);
                  }}
                >
                  <Play /> Agree and start
                </button>
              </>
            )}
          </div>
        ) : (
          <>
            {run && (
              <div className="agent-detail" aria-live="polite">
                {routes[run.route]}
                {run.reason && run.reason !== "cancelled" && <> · {reason(run.reason)}</>}
                {run.route === "ours" && (
                  <div>
                    {currency.format(run.spentMicrousd / 1e6)} of{" "}
                    {currency.format(run.capMicrousd / 1e6)}
                  </div>
                )}
              </div>
            )}
            {run?.route === "claude" && run.status === "running" && (
              <button className="primary" disabled={busy} onClick={() => openTerminal(run)}>
                <ExternalLink /> Open terminal
              </button>
            )}
            {setup && (
              <Computer
                setup={setup}
                dismiss={() => {
                  heading.current?.focus();
                  dismiss();
                }}
              />
            )}
            {resume && (
              <button
                className="primary"
                disabled={busy || offline || !allowed(resume)}
                onClick={() => choose(resume)}
              >
                <Play /> Continue
              </button>
            )}
            {resume && !allowed(resume) && <div className="agent-detail">{fact(resume)}</div>}
            {error && <Failed>{error}</Failed>}
            {offline && <Offline className="agent-state" onRetry={refresh} />}
            <Versions versions={versions} />
            {!active && (
              <div className="agent-ask">
                {choices
                  .filter((choice) => choice !== resume)
                  .map((option) => (
                    <button
                      className="agent-choice"
                      key={option.route}
                      disabled={busy || offline || !allowed(option)}
                      onClick={() => choose(option)}
                    >
                      <span>
                        {routes[option.route]} <span className="agent-detail">{fact(option)}</span>
                      </span>
                      {allowed(option) && <ChevronRight />}
                    </button>
                  ))}
              </div>
            )}
          </>
        )}
      </section>
      <RobotCard id={id} />
    </>
  );
}
