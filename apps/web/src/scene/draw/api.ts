import type { components } from "@twin/contracts";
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
  body: Request | Schema["DrawScore"],
  signal: AbortSignal,
) {
  await accountReady();
  const response = await fetch(url, {
    method,
    signal,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (
    response.status === 409 &&
    ((await response.json()) as { code: string }).code === "over_limit"
  )
    throw new DailyLimit();
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as Job;
}

export function draws(place: string, signal: AbortSignal) {
  const base = sceneBase(place) + "/draw";
  const jobs = base + "/jobs";
  return {
    status: () => read<Status>(base + "/status", signal),
    list: () => read<Job[]>(jobs, signal),
    get: (id: string) => read<Job>(jobs + "/" + id, signal),
    start: (request: Request) => save(base, "POST", request, signal),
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
