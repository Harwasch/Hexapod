import { consent } from "@/account/choices";
import type { components } from "@twin/contracts";
import { useCallback, useEffect, useRef, useState } from "react";
import { read, sceneBase, SceneError, sceneHeaders } from "../api";
import type { Mark } from "./marks";

type Schemas = components["schemas"];
export type Alert = Schemas["AlertRead"];

async function send(path: string, method: string, body?: Schemas["AlertUpdate"]) {
  const response = await fetch(path, {
    method,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) throw new SceneError(response.status);
  return response;
}

/** "tell me every time the door opens" and "The door opens" are the same alert. */
export function tidy(text: string) {
  const bare = text
    .trim()
    .replace(/^(please\s+)?((tell|notify|alert|show)\s+me\s+)?/i, "")
    .replace(/^(every\s?time|each time|whenever|when|if)\s+(that\s+)?/i, "")
    .replace(/[.!\s]+$/, "");
  return bare.charAt(0).toUpperCase() + bare.slice(1);
}

export interface Alerts {
  /** The cameras here are checked at all, so an alert can be added. */
  available: boolean;
  /** The day's checks are used up: nothing is watched before this time. */
  pausedUntil: number | null;
  list: Alert[];
  /** Adds an alert, or rewords `id`. */
  save: (text: string, id?: string) => Promise<void>;
  notify: (id: string, on: boolean) => Promise<void>;
  remove: (id: string) => Promise<void>;
}

const REFRESH_MS = 60_000;

/** The place's alerts. Empty while unknown, and for good on an older API. */
export function useAlerts(place: string): Alerts {
  const [state, setState] = useState({
    available: false,
    pausedUntil: null as number | null,
    alerts: [] as Alert[],
  });
  const base = sceneBase(place) + "/alerts";
  const reload = useCallback(
    (signal: AbortSignal) =>
      read<Partial<Schemas["Alerts"]>>(base, signal).then((next) => {
        if (Array.isArray(next.alerts))
          setState({
            available: next.available === true,
            pausedUntil: next.pausedUntil ? Date.parse(next.pausedUntil) : null,
            alerts: next.alerts,
          });
      }),
    [base],
  );
  useEffect(() => {
    const request = new AbortController();
    const load = () => {
      if (!document.hidden) void reload(request.signal).catch(() => undefined);
    };
    load();
    // Another tab or person may have changed them, and a daily limit pauses them.
    const timer = setInterval(load, REFRESH_MS);
    document.addEventListener("visibilitychange", load);
    return () => {
      request.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, [reload]);
  const change = async (path: string, method: string, body?: Schemas["AlertUpdate"]) => {
    if (method === "POST") await consent(["provider"]);
    await send(path, method, body);
    await reload(new AbortController().signal);
  };
  const one = (id: string) => base + "/" + encodeURIComponent(id);
  return {
    available: state.available,
    pausedUntil: state.pausedUntil,
    list: state.alerts,
    save: (text, id) => change(id ? one(id) : base, id ? "PATCH" : "POST", { text }),
    notify: (id, notify) => change(one(id), "PATCH", { notify }),
    remove: (id) => change(one(id), "DELETE"),
  };
}

/** A hit older than this when it arrives is history, not news. */
const NEWS_MS = 120_000;
const SHOWN_MS = 8000;

/** The browser's own notice, for a page in the background. Asked for only on a press. */
export function askToNotify() {
  if ("Notification" in window && Notification.permission === "default")
    void Notification.requestPermission().catch(() => undefined);
}

/** The newest hit of an alert that should notify, for a few seconds after it arrives. */
export function useNews(marks: Mark[], alerts: Alert[]) {
  const [news, setNews] = useState<Mark | null>(null);
  const known = useRef<ReadonlySet<string> | null>(null);
  useEffect(() => {
    const hits = marks.filter((m) => m.alert);
    const before = known.current;
    known.current = new Set(hits.map((m) => m.id));
    // What was there when the page opened is not new.
    if (!before) return;
    const fresh = hits.findLast(
      (m) =>
        !before.has(m.id) &&
        Date.now() - m.t < NEWS_MS &&
        alerts.some((a) => a.id === m.alert && a.notify),
    );
    if (!fresh) return;
    setNews(fresh);
    if (document.hidden && "Notification" in window && Notification.permission === "granted")
      try {
        new Notification(fresh.text, { tag: fresh.alert ?? undefined });
      } catch {
        // Android allows this only from a service worker: the page's own notice remains.
      }
  }, [marks, alerts]);
  useEffect(() => {
    if (!news) return;
    const timer = setTimeout(() => setNews(null), SHOWN_MS);
    return () => clearTimeout(timer);
  }, [news]);
  return [news, () => setNews(null)] as const;
}
