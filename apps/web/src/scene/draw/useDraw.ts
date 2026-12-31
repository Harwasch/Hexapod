import { useCallback, useEffect, useState } from "react";
import type { DrawPoll } from "./poll";
import { SceneError } from "../api";
import { DailyLimit, draws, type Job, type Request, type Status } from "./api";

type Task =
  | { type: "load"; model?: Job["model"] }
  | { type: "start"; body: Request; group?: string }
  | { type: "poll"; job: Job }
  | { type: "score"; job: Job; score: Job["score"] };

const unavailable = (reason: unknown) =>
  reason instanceof SceneError && [401, 403, 404].includes(reason.status);

const running = (job: Job) => job.status !== "done" && job.status !== "failed";

export function useDraw(place: string, wake?: () => void, poll?: DrawPoll, group?: string) {
  const [status, setStatus] = useState<Status>();
  const [model, setModel] = useState<Job["model"]>("atlas");
  const [sensor, setSensor] = useState("");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selected, select] = useState<Job>();
  const [task, setTask] = useState<Task | null>({ type: "load" });
  const [error, setError] = useState<string>();
  const [finished, setFinished] = useState<string>();

  useEffect(() => {
    if (!task || error) return;
    const controller = new AbortController();
    const { signal } = controller;
    const api = draws(place, signal, wake, poll);
    async function run(action: Task) {
      if (action.type === "load") {
        const info = await api.status().catch(() => undefined);
        if (signal.aborted) return;
        if (!info?.enabled || !info.models?.[0]) {
          setStatus(undefined);
          return;
        }
        const list = await api.list().catch((reason: unknown) => {
          if (!signal.aborted && !unavailable(reason)) setStatus(info);
          throw reason;
        });
        if (signal.aborted) return;
        const active = list.find((row) => !row.automatic && running(row));
        setStatus(info);
        setJobs(list);
        const preferred = action.model;
        setModel(
          active?.model ??
            (preferred && info.models.includes(preferred) ? preferred : info.models[0]),
        );
        setSensor(active?.hiddenSensorId ?? "");
        setTask(active ? { type: "poll", job: active } : null);
        return;
      }
      if (action.type === "score") {
        const saved = await api.score(action.job.id, action.score);
        if (signal.aborted) return;
        setJobs((rows) => rows.map((row) => (row.id === saved.id ? saved : row)));
        select((current) =>
          current?.id === saved.id ? { ...current, score: saved.score } : current,
        );
        setTask(null);
        return;
      }
      const job =
        action.type === "start"
          ? await api.start(action.body, action.group)
          : await api.poll(action.job.id);
      if (signal.aborted) return;
      if (running(job)) {
        setTask({ type: "poll", job });
        return;
      }
      select(job);
      setFinished(job.id);
      setJobs((rows) => [job, ...rows.filter((row) => row.id !== job.id)]);
      setTask(null);
    }
    void run(task).catch((reason: unknown) => {
      if (signal.aborted) return;
      if (unavailable(reason)) {
        setStatus(undefined);
        return;
      }
      if (reason instanceof DailyLimit && task.type === "start") {
        setStatus(
          (current) =>
            current && {
              ...current,
              remainingByModelUsd: { ...current.remainingByModelUsd, [task.body.model]: 0 },
            },
        );
        setTask(null);
        return;
      }
      setError(reason instanceof TypeError ? "Offline" : "Failed");
    });
    return () => controller.abort();
  }, [place, task, error, wake, poll]);

  // Refresh the reservation and sensor list once after settlement, never on an idle interval.
  useEffect(() => {
    if (!finished) return;
    const controller = new AbortController();
    const { signal } = controller;
    void draws(place, signal)
      .status()
      .then((info) => {
        if (signal.aborted) return;
        setStatus(info.enabled && info.models.length ? info : undefined);
        const first = info.models[0];
        if (first) setModel((current) => (info.models.includes(current) ? current : first));
        setSensor((current) => (info.sensors.some((s) => s.id === current) ? current : ""));
      })
      .catch((reason: unknown) => {
        if (!signal.aborted && unavailable(reason)) setStatus(undefined);
      });
    return () => controller.abort();
  }, [place, finished]);

  // A picture can arrive before Atlas finishes deleting its assets.
  const updateDeletion = useCallback((latest: Job) => {
    const update = (row: Job) =>
      row.id === latest.id
        ? {
            ...row,
            unconfirmedAssets: latest.unconfirmedAssets,
            cleanupPending: latest.cleanupPending,
          }
        : row;
    setJobs((rows) => rows.map(update));
    select((row) => row && update(row));
  }, []);
  const cleanupId =
    selected && (selected.cleanupPending || selected.unconfirmedAssets) ? selected.id : undefined;
  const limited =
    status &&
    (!status.requestLimitUsd ||
      (status.remainingByModelUsd?.[model] ?? status.remainingUsd) < status.requestLimitUsd);
  const result = status && selected?.status === "done" ? selected : undefined;
  const idle = !task && !result;
  const problem =
    error ?? (idle && limited ? "Daily limit reached" : idle && selected ? "Failed" : undefined);
  const camera =
    task?.type === "start"
      ? task.body.camera
      : task?.type === "poll"
        ? task.job.camera
        : result?.camera;
  function start(camera: Job["camera"], retry?: Job) {
    select(undefined);
    setFinished(undefined);
    setTask({
      type: "start",
      group,
      body: {
        camera,
        model: retry?.model ?? model,
        hiddenSensorId: retry ? retry.hiddenSensorId : sensor || null,
        idempotencyKey: crypto.randomUUID(),
      },
    });
  }
  function retry() {
    // Preserve the exact body/key for an ambiguous POST. Only a terminal
    // failure needs another request; a failed poll or score repeats just that read/write.
    setError(undefined);
    if (idle && limited) {
      select(undefined);
      setStatus(undefined);
      setTask({ type: "load", model });
    } else if (!task && selected) start(selected.camera, selected);
  }
  const back = useCallback(() => {
    select(undefined);
    setError(undefined);
    setTask((current) => (!error && current?.type === "score" ? current : null));
  }, [error]);
  return {
    status,
    setStatus,
    setJobs,
    select,
    updateDeletion,
    cleanupId,
    unconfirmed: selected?.unconfirmedAssets,
    limited,
    model,
    sensor,
    setSensor,
    camera,
    result,
    problem,
    retry,
    back,
    start,
    progress:
      task?.type === "poll" ? task.job.stage : task?.type === "start" ? "queued" : undefined,
    saving: task?.type === "score",
    history: jobs.filter(
      (job) => job.model === (result?.model ?? model) && job.status === "done" && job.pictureUrl,
    ),
    choose(next: Job["model"]) {
      back();
      setModel(next);
    },
    open(job: Job) {
      back();
      select(job);
    },
    score(value: Job["score"]) {
      if (result)
        setTask({ type: "score", job: result, score: value === result.score ? null : value });
    },
  };
}

// Auto checks its current job even when it has moved out of view.
// Manual draws and history only need to refresh the selected picture.
export function useSelectedDeletion(
  place: string,
  cleanupId: string | undefined,
  updateDeletion: (job: Job) => void,
) {
  useEffect(() => {
    if (!cleanupId) return;
    const controller = new AbortController();
    const { signal } = controller;
    const api = draws(place, signal);
    let attempts = 0;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      const latest = await api.get(cleanupId).catch(() => undefined);
      if (signal.aborted) return;
      if (latest) updateDeletion(latest);
      if ((!latest || latest.cleanupPending || latest.unconfirmedAssets) && ++attempts < 15)
        timer = setTimeout(() => void refresh(), 5000);
    };
    timer = setTimeout(() => void refresh(), 5000);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [place, cleanupId, updateDeletion]);
}
