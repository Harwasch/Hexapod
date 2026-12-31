import { consent } from "@/account/choices";
import type { components } from "@twin/contracts";
import { DrawPoll } from "./poll";
import { accountReady } from "../account";
import { read, sceneBase, SceneError, sceneHeaders } from "../api";

type Schema = components["schemas"];
export type Job = Schema["DrawJob"];
export type Request = Schema["DrawRequest"];
export type Status = Schema["DrawStatus"];
export const names = { atlas: "Atlas", worldverse: "WorldVerse" };

export class DailyLimit extends Error {}

async function save(
  url: string,
  method: "POST" | "PUT",
  body: Request | Schema["DrawScore"] | null,
  signal: AbortSignal,
) {
  await accountReady();
  signal.throwIfAborted();
  // After dispatch an automatic POST must return its id so we can cancel
  // the job even if the view has already closed.
  const automatic = body && "automatic" in body && body.automatic;
  const response = await fetch(url, {
    method,
    signal: automatic ? undefined : signal,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
    keepalive: body === null,
  });
  if (
    response.status === 409 &&
    ((await response.json()) as { code: string }).code === "over_limit"
  )
    throw new DailyLimit();
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as Job;
}

export function draws(
  place: string,
  signal: AbortSignal,
  wake?: () => void,
  poll = new DrawPoll(),
) {
  const base = sceneBase(place) + "/draw";
  const jobs = base + "/jobs";
  const get = (id: string) => read<Job>(jobs + "/" + id, signal);
  return {
    status: () => read<Status>(base + "/status", signal),
    list: () => read<Job[]>(jobs, signal),
    get,
    poll: async (id: string) => {
      await poll.wait(signal);
      signal.throwIfAborted();
      return get(id);
    },
    start: async (request: Request, group?: string) => {
      if (request.model === "atlas") await consent(["drawProvider"]);
      // Older servers ignore unknown query parameters but reject extra body fields.
      const url = group ? base + "?sceneGroup=" + encodeURIComponent(group) : base;
      const job = await save(url, "POST", request, signal);
      if (!signal.aborted && job.status === "queued") wake?.();
      return job;
    },
    cancel: (id: string) => save(jobs + "/" + id + "/cancel", "POST", null, signal),
    score: (id: string, score: Job["score"]) =>
      save(jobs + "/" + id + "/score", "PUT", { score }, signal),
  };
}

/** The API returns root-relative private routes. Never forward credentials to an image host. */
export async function pixels(path: string, signal: AbortSignal) {
  await accountReady();
  if (!path.startsWith("/api/v1/scenes/")) throw new SceneError(400);
  const response = await fetch((import.meta.env.VITE_API_BASE_URL ?? "") + path, {
    signal,
    cache: "no-store",
    headers: sceneHeaders(),
  });
  if (!response.ok) throw new SceneError(response.status);
  return response.blob();
}
