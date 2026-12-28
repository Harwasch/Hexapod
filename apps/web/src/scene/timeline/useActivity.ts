import { useEffect, useState } from "react";
import { SceneError } from "../api";
import { readActivity, type Activity } from "../progress";

/** Activity re-read while data arrives, and while it does not. */
const LIVE_MS = 5000;
const IDLE_MS = 15000;

/**
 * When data reached the place, re-read on a timer. `null` while unknown, and for good where
 * the API has no activity route.
 */
export function useActivity(place: string, start: number, live: boolean) {
  const [activity, setActivity] = useState<Activity | null>(null);
  useEffect(() => {
    const request = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      try {
        const next = await readActivity(place, start, Date.now(), request.signal);
        if (request.signal.aborted) return;
        setActivity(next);
      } catch (error) {
        if (request.signal.aborted) return;
        if (error instanceof SceneError && (error.status === 404 || error.status === 405)) return;
      }
      timer = setTimeout(() => void tick(), live ? LIVE_MS : IDLE_MS);
    }
    void tick();
    return () => {
      request.abort();
      clearTimeout(timer);
    };
  }, [place, start, live]);
  return activity;
}
