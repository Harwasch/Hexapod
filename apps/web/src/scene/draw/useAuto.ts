import { useCallback, useLayoutEffect, useState } from "react";
import { DailyLimit, draws, pixels, type Job, type Status } from "./api";
import type { DrawPoll } from "./poll";
import type { DrawCamera } from "./camera";
import { changes } from "./change";
import type { useDraw } from "./useDraw";

export const IDLE_MS = 5 * 60_000;
const REST_MS = 500;
const DELETION = "Auto off · Deletion unconfirmed";
const LIMIT = "Daily limit reached";

export function left(status: Status, model: Job["model"]) {
  const price = status.pictureUsd?.[model];
  const balance = status.remainingByModelUsd?.[model];
  if (!price || balance === undefined) return;
  return Math.floor(Math.round(balance * 1e6) / (price * 1e6));
}

export function useAuto(
  place: string,
  view: DrawCamera,
  draw: ReturnType<typeof useDraw>,
  wake?: () => void,
  poll?: DrawPoll,
  group?: string | null,
) {
  const { model, select, setJobs, setStatus, updateDeletion } = draw;
  const enabled = !!draw.status && !draw.sensor;
  // null is a group outside the place frame. An older snapshot may have no group id.
  const [session, setSession] = useState<{ group?: string }>();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [urls, setUrls] = useState<string[]>([]);
  const leave = useCallback(
    (message = "") => {
      setSession(undefined);
      setReason(message);
      setBusy(false);
      setUrls([]);
      select(undefined);
    },
    [select],
  );

  useLayoutEffect(() => {
    if (!session) return;
    if (group === null || session.group !== group) return leave();
    if (!enabled) return;
    const cameraGroup = session.group;
    const controller = new AbortController();
    const { signal } = controller;
    const api = draws(place, signal, wake, poll);
    const video = changes(view.videos);
    const pictures: string[] = [];
    let revision = 0;
    let current: Job | undefined;
    let cancelled: string | undefined;
    let running = false;
    let waiting = false;
    let stopped = "";
    let failures = 0;
    let rest: ReturnType<typeof setTimeout>;
    let idle: ReturnType<typeof setTimeout>;
    let lastTouch = Date.now();

    function clearPictures() {
      for (const url of pictures.splice(0)) URL.revokeObjectURL(url);
      setUrls([]);
      select(undefined);
    }

    function stop(message: string) {
      stopped = message;
      clearTimeout(idle);
      // Keep the last paid picture available for scoring until the next move.
      if ((message === LIMIT || message === DELETION) && pictures.length) setReason(message);
      else leave(message);
    }
    function cancel() {
      if (!current || current.status === "drawing" || cancelled === current.id) return;
      const job = current;
      cancelled = job.id;
      // This request must survive navigation and cancellation of our poll.
      void draws(place, new AbortController().signal)
        .cancel(job.id)
        .catch(() => undefined);
    }
    function touch() {
      if (stopped) return;
      lastTouch = Date.now();
      clearTimeout(idle);
      idle = setTimeout(() => stop("Auto off · Inactive"), IDLE_MS);
    }
    function moved() {
      if (stopped) return leave(stopped);
      revision++;
      cancel();
      if (pictures.length) clearPictures();
      waiting = false;
      clearTimeout(rest);
      rest = setTimeout(request, REST_MS);
    }
    function request() {
      if (stopped || signal.aborted) return;
      if (document.hidden) return stop("Auto off · Tab hidden");
      if (Date.now() - lastTouch >= IDLE_MS) return stop("Auto off · Inactive");
      if (running) {
        waiting = true;
        return;
      }
      running = true;
      waiting = false;
      setBusy(true);
      video.reset();
      void run(revision)
        .catch((error: unknown) => {
          if (signal.aborted) return;
          if (error instanceof DailyLimit) {
            setStatus(
              (info) =>
                info && {
                  ...info,
                  remainingByModelUsd: { ...info.remainingByModelUsd, [model]: 0 },
                },
            );
            stop(LIMIT);
          } else {
            // A lost response or image cannot justify a new paid request.
            cancel();
            stop("Auto off · Offline");
          }
        })
        .finally(() => {
          if (signal.aborted) return;
          running = false;
          setBusy(false);
          if (waiting) request();
        });
    }

    async function show(job: Job, version: number) {
      if (!job.pictureUrl || version !== revision) return;
      const blob = await pixels(job.pictureUrl, signal);
      if (signal.aborted || version !== revision) return;
      const image = new Image();
      const url = URL.createObjectURL(blob);
      try {
        image.src = url;
        await image.decode();
        if (signal.aborted || version !== revision) return;
        const expired = pictures.length === 2 && pictures.shift();
        if (expired) URL.revokeObjectURL(expired);
        pictures.push(url);
        select(job);
        setUrls([...pictures]);
      } finally {
        if (!pictures.includes(url)) URL.revokeObjectURL(url);
      }
    }

    async function run(version: number) {
      const body = {
        camera: view.capture(),
        model,
        automatic: true,
        idempotencyKey: crypto.randomUUID(),
      };
      let job = await api.start(body, cameraGroup);
      while (job.status !== "done" && job.status !== "failed") {
        current = job;
        if (signal.aborted || version !== revision) cancel();
        if (signal.aborted) return;
        job = await api.poll(job.id);
      }
      current = undefined;
      if (signal.aborted) return;
      if (job.status === "done") {
        failures = 0;
        setJobs((rows) => [job, ...rows.filter((row) => row.id !== job.id)]);
      }
      const [info] = await Promise.all([api.status(), job.status === "done" && show(job, version)]);
      if (signal.aborted) return;
      if (!info.enabled || !info.models.includes(model)) {
        setStatus(undefined);
        return stop("Auto off · Unavailable");
      }
      setStatus(info);
      // Show the picture immediately. Hold the next submission until the worker
      // confirms deletion, even if the user moved or this draw failed.
      if (job.cleanupPending) {
        setBusy(false);
        const deadline = Date.now() + 75_000;
        do {
          job = await api.poll(job.id);
          if (signal.aborted) return;
        } while (job.cleanupPending && !job.unconfirmedAssets && Date.now() < deadline);
        updateDeletion(job);
      }
      if (job.unconfirmedAssets || job.cleanupPending) return stop(DELETION);
      if (
        (info.remainingByModelUsd?.[model] ?? info.remainingUsd) < info.requestLimitUsd ||
        job.errorCode === "over_limit"
      )
        return stop(LIMIT);
      if (job.status === "failed") {
        if (job.errorCode === "cancelled") {
          if (version === revision) stop("Auto off · Cancelled");
          return;
        }
        if (++failures === 2) return stop("Auto off · Two failures");
        if (version === revision) rest = setTimeout(request, REST_MS);
      }
    }

    const visibility = () => {
      if (document.hidden && !stopped) stop("Auto off · Tab hidden");
    };
    const back = () => stop("Auto off · Back");
    const unwatch = view.watch(moved, touch);
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("popstate", back);
    touch();
    rest = setTimeout(request, REST_MS);
    const interval = setInterval(() => {
      if (!stopped && pictures.length && !running && video.check()) request();
    }, 1000);
    return () => {
      controller.abort();
      cancel();
      unwatch();
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("popstate", back);
      clearTimeout(rest);
      clearTimeout(idle);
      clearInterval(interval);
      for (const url of pictures) URL.revokeObjectURL(url);
    };
  }, [
    enabled,
    session,
    model,
    view,
    place,
    select,
    setStatus,
    setJobs,
    updateDeletion,
    wake,
    poll,
    group,
  ]);

  return {
    on: !!session && !reason,
    session: !!session,
    busy,
    urls,
    reason,
    leave,
    start() {
      setReason("");
      if (group !== null) setSession({ group });
    },
  };
}
