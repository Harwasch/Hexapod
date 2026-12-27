import type { components } from "@twin/contracts";
import { apiBase, SceneError, sceneHeaders } from "../api";
import type { ScenePose } from "./pose";

export type PlaceScenes = components["schemas"]["PlaceScenes"];
export type PlacementBatch = components["schemas"]["PlacementBatch"];

const place = (id: string) => apiBase + "/places/" + encodeURIComponent(id);

/** GET /places/{id}/scenes: the place's scenes, how each is placed, and the links between. */
export async function readScenes(id: string, signal?: AbortSignal) {
  const response = await fetch(place(id) + "/scenes", {
    signal,
    cache: "no-store",
    headers: sceneHeaders(),
  });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as PlaceScenes;
}

async function post(path: string, body?: object) {
  const response = await fetch(path, {
    method: "POST",
    headers: { ...sceneHeaders(), ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as PlacementBatch;
}

/** POST /places/{id}/scenes/{group}/pose: place a scene by hand. Undoable by its batch. */
export function placeScene(id: string, group: string, pose: ScenePose) {
  return post(place(id) + "/scenes/" + encodeURIComponent(group) + "/pose", pose);
}

/** POST /places/{id}/placements/{batch}/undo: put back every scan the batch moved. */
export function undoPlacement(id: string, batch: string) {
  return post(place(id) + "/placements/" + encodeURIComponent(batch) + "/undo");
}
