import { useCallback, useEffect, useState } from "react";
import { getAgentStatus, setAgentEnabled, AgentConflict } from "../api";
import {
  cancel,
  latest,
  live,
  options,
  pollRun,
  reason,
  start,
  terminal,
  type Client,
  type Option,
  type Run,
  type Version,
} from "./runs";

interface Model {
  choices: Option[];
  run?: Run;
  versions: Version[];
  enabled?: boolean;
  setup?: { client: Client; key: string };
}

export function useRuns(id: string) {
  const [model, setModel] = useState<Model>();
  const [acting, setActing] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const busy = acting || refreshing;
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  // A run can change both the allowance and which routes need consent.
  const refresh = useCallback(() => {
    setRefreshing(true);
    setRevision((value) => value + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      const choices = await options(id, signal);
      if (signal.aborted) return;
      if (!choices?.length || choices.every((option) => option.reason === "not_offered")) {
        setModel({ choices: [], versions: [] });
        return;
      }
      const [run, status] = await Promise.all([latest(id, signal), getAgentStatus(id, signal)]);
      if (signal.aborted) return;
      setModel((previous) => ({
        choices,
        run,
        versions: status.versions ?? [],
        enabled: status.agentEnabled,
        setup: live(run) && run?.id === previous?.run?.id ? previous?.setup : undefined,
      }));
      setOffline(false);
    }
    void load()
      .catch(() => {
        if (!signal.aborted) setOffline(true);
      })
      .finally(() => {
        if (!signal.aborted) setRefreshing(false);
      });
    return () => controller.abort();
  }, [id, revision]);

  const active = live(model?.run) ? model?.run?.id : undefined;
  useEffect(() => {
    if (!active || busy) return;
    let timer: number | undefined;
    let request: AbortController | undefined;
    async function poll() {
      if (!active || document.hidden) return;
      request = new AbortController();
      const { signal } = request;
      try {
        const [run, status] = await Promise.all([
          pollRun(id, active, signal),
          getAgentStatus(id, signal),
        ]);
        if (signal.aborted) return;
        setOffline(false);
        setModel(
          (previous) =>
            previous && {
              ...previous,
              run,
              versions: status.versions ?? [],
              setup: live(run) ? previous.setup : undefined,
            },
        );
        if (!live(run)) {
          refresh();
          return;
        }
      } catch {
        if (signal.aborted) return;
        setOffline(true);
      }
      timer = window.setTimeout(() => void poll(), 2000);
    }
    function stop() {
      request?.abort();
      window.clearTimeout(timer);
    }
    function visibility() {
      stop();
      if (!document.hidden) void poll();
    }
    if (!document.hidden) timer = window.setTimeout(() => void poll(), 2000);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [active, busy, id, refresh]);

  async function act(action: () => Promise<void>) {
    setActing(true);
    setError("");
    try {
      await action();
    } catch (error) {
      setError(error instanceof AgentConflict && error.code ? reason(error.code) : "Retry");
      refresh();
    } finally {
      setActing(false);
    }
  }

  function build(option: Option, client?: Client) {
    void act(async () => {
      const { run, placeKey } = await start(id, option, client);
      setModel(
        (previous) =>
          previous && {
            ...previous,
            run,
            enabled: true,
            setup: client && placeKey && live(run) ? { client, key: placeKey } : undefined,
          },
      );
      if (!live(run)) refresh();
    });
  }

  function stop(run: Run) {
    void act(async () => {
      const result = await cancel(id, run.id);
      setModel((previous) => previous && { ...previous, run: result, setup: undefined });
      refresh();
    });
  }

  function disable() {
    void act(async () => {
      await setAgentEnabled(id, false, undefined, "web");
      setModel((previous) => previous && { ...previous, enabled: false, setup: undefined });
      refresh();
    });
  }

  return {
    model,
    busy,
    error,
    offline,
    refresh,
    build,
    stop,
    disable,
    openTerminal: (run: Run) => void act(() => terminal(id, run.id)),
    dismiss: () => setModel((previous) => previous && { ...previous, setup: undefined }),
  };
}
