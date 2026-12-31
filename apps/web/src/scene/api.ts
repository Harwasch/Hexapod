import { directPlaces, selected, resumeSelection } from "../account/selection";
import { consent } from "@/account/choices";
import type { components } from "@twin/contracts";
import { useSettings } from "@/state/settings";
import { accountReady, customerToken } from "./account";

export type Failure = "token" | "missing" | "offline";
export const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1";
export const sceneBase = (id: string) => apiBase + "/scenes/" + encodeURIComponent(id);

// UI hint only. The API checks every permission against the stored grant.
export function isBrowserSession() {
  return useSettings.getState().writeToken.trim().startsWith("hex_browser_");
}

/** The account's own credential: the sign-in, else the key saved in this browser. */
export function accountHeaders(): Record<string, string> {
  if (import.meta.env.VITE_ORGANIZATIONS === "true") {
    const tenant = selected();
    if (tenant && customerToken())
      return { Authorization: "Bearer " + customerToken(), "X-Organization": tenant };
  }
  const token = customerToken() || useSettings.getState().writeToken.trim();
  return token ? { Authorization: "Bearer " + token } : {};
}

let openPlace = "";
export function opening(id: string) {
  if (id !== openPlace) directPlaces.delete(openPlace);
  openPlace = id;
}

let placeKey = "";
/** While a visitor's own scan is open, its key speaks for this page and the account doesn't. */
export function setPlaceKey(key: string) {
  if (import.meta.env.VITE_ORGANIZATIONS === "true") opening("");
  placeKey = key;
}

export function placeHeaders(id: string): Record<string, string> {
  if (placeKey) return { Authorization: "Bearer " + placeKey };
  const headers = accountHeaders();
  if (directPlaces.has(id)) delete headers["X-Organization"];
  return headers;
}

export function sceneHeaders(): Record<string, string> {
  if (import.meta.env.VITE_ORGANIZATIONS === "true") return placeHeaders(openPlace);
  return placeKey ? { Authorization: "Bearer " + placeKey } : accountHeaders();
}

/** Pre-wake: start the idle-stopped room and scene services when a place opens.
 * Fire and forget; a failed wake changes nothing in the viewer. */
export function wakeLive(): Promise<void> {
  // A visitor's scan woke them when it was made, and its key may do nothing else.
  if (placeKey) return Promise.resolve();
  return fetch(apiBase + "/live/wake", { method: "POST", headers: sceneHeaders() }).then(
    () => undefined,
    () => undefined,
  );
}

export class SceneError extends Error {
  constructor(readonly status: number) {
    super("Scene unavailable");
  }
}

/** Only an opening read may try the object's own membership or email grant.
 * Edits, credentials and uploads use the scope established by that read. */
export async function readPlace(id: string, path: string, signal: AbortSignal) {
  const headers = placeHeaders(id);
  const team = headers["X-Organization"];
  const response = await fetch(path, { signal, cache: "no-store", headers });
  if (response.status !== 404 || !team || !headers.Authorization) return response;
  signal.throwIfAborted();
  const direct = await fetch(path, {
    signal,
    cache: "no-store",
    headers: { Authorization: headers.Authorization },
  });
  signal.throwIfAborted();
  if (direct.ok && selected() === team && headers.Authorization === "Bearer " + customerToken())
    directPlaces.add(id);
  return direct;
}

async function teamRead(path: string, signal: AbortSignal) {
  const match = /^\/scenes\/([^/]+)\/(?:snapshot|sensors)$/.exec(path.slice(apiBase.length));
  if (match?.[1]) return readPlace(decodeURIComponent(match[1]), path, signal);
  const list = /^\/scenes(?:\/(?:active|starts))?(?:\?|$)/.test(path.slice(apiBase.length));
  const headers = list ? accountHeaders() : sceneHeaders();
  const response = await fetch(path, { signal, cache: "no-store", headers });
  if (response.status === 404 && headers["X-Organization"] === selected() && selected())
    await resumeSelection(customerToken());
  return response;
}

export async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  const ready = accountReady();
  if (ready) await ready;
  const response =
    import.meta.env.VITE_ORGANIZATIONS === "true" && !placeKey && selected() && customerToken()
      ? await teamRead(path, signal)
      : await fetch(path, { signal, cache: "no-store", headers: sceneHeaders() });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as T;
}

type AgentEnabled = components["schemas"]["AgentEnabled"];
type AgentSwitch = components["schemas"]["AgentSwitch"];
const agentSwitch = (id: string) => sceneBase(id) + "/agent/enabled";

export function getAgentEnabled(id: string, signal: AbortSignal) {
  return read<AgentEnabled>(agentSwitch(id), signal);
}

/** The person's yes or withdrawal, recorded as consent with where it was given. */
export async function setAgentEnabled(
  id: string,
  enabled: boolean,
  signal?: AbortSignal,
  source?: AgentSwitch["source"],
) {
  if (enabled) await consent(["provider", "openai"]);
  const response = await fetch(agentSwitch(id), {
    method: "PUT",
    signal,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify((source ? { enabled, source } : { enabled }) satisfies AgentSwitch),
  });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as AgentEnabled;
}

type AgentStatus = components["schemas"]["AgentStatus"];
type Publication = components["schemas"]["Publication"];
type VersionCompare = components["schemas"]["VersionCompare"];
type ModelEdits = components["schemas"]["ModelEdits"];
export type ModelEdit = ModelEdits["edits"][number];
const agentBase = (id: string) => sceneBase(id) + "/agent";

/** Thrown for a 409 the caller can act on: `stale_version`, `agent_disabled`, ... */
export class AgentConflict extends SceneError {
  constructor(readonly code: string | undefined) {
    super(409);
  }
}

async function send<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const ready = accountReady();
  if (ready) await ready;
  const response = await fetch(path, {
    method: "POST",
    signal,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 409) {
    const problem = (await response.json().catch(() => ({}))) as { code?: string };
    throw new AgentConflict(problem.code);
  }
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as T;
}

/** The agent record with its newest 50 steps; `stepsBefore` pages to older ones. Cheap to poll. */
export function getAgentStatus(id: string, signal: AbortSignal, stepsBefore?: number) {
  const query = stepsBefore === undefined ? "" : `?stepsBefore=${stepsBefore}`;
  return read<AgentStatus>(agentBase(id) + query, signal);
}

/** The Simulator's Run: queue a modeling pass. */
export function runSimulator(id: string, signal?: AbortSignal) {
  return send<AgentStatus>(agentBase(id) + "/tasks", { source: "simulator" }, signal);
}

/** Held-out photo and render pairs for a version, from the judge's stored renders. */
export function compareVersion(id: string, version: number, signal: AbortSignal) {
  return read<VersionCompare>(`${agentBase(id)}/versions/${version}/compare`, signal);
}

/** Move or hide objects of the latest version; 409 `stale_version` if `version` is not it. */
export function editVersion(id: string, version: number, edits: ModelEdit[], signal?: AbortSignal) {
  const body: ModelEdits = { edits };
  return send<Publication>(`${agentBase(id)}/versions/${version}/edits`, body, signal);
}

/** One object's full mesh in place metres (+Y up), offset applied: triangles-v1 up to 1 MB,
 * else a binary GLB. `key` is the object's stable id. */
export async function getObjectMesh(
  id: string,
  version: number,
  key: string,
  signal: AbortSignal,
  format: "auto" | "triangles-v1" | "glb" = "auto",
) {
  const query = format === "auto" ? "" : `?format=${format}`;
  const path = `${agentBase(id)}/versions/${version}/elements/${encodeURIComponent(key)}/mesh${query}`;
  const response = await fetch(path, { signal, cache: "no-store", headers: sceneHeaders() });
  if (!response.ok) throw new SceneError(response.status);
  const kind =
    response.headers.get("Content-Type") === "model/gltf-binary" ? "glb" : "triangles-v1";
  return { format: kind, data: await response.arrayBuffer() };
}

/** A new version copying `version`, edits included. */
export function restoreVersion(id: string, version: number, signal?: AbortSignal) {
  return send<Publication>(`${agentBase(id)}/versions/${version}/restore`, {}, signal);
}

export function failure(error: unknown): Failure {
  if (error instanceof SceneError) {
    if (error.status === 401 || error.status === 403) return "token";
    // FastAPI rejects malformed UUIDs before looking up the scene.
    if (error.status === 404 || error.status === 422) return "missing";
  }
  return "offline";
}

export const cameraPath = (id: string) =>
  apiBase + "/places/" + encodeURIComponent(id) + "/browser-camera";

/** Whether this place may use a browser as a camera, or null. Asked when the dialog opens. */
export async function browserCamera(
  id: string,
  signal: AbortSignal,
): Promise<components["schemas"]["BrowserCameraOffer"] | null> {
  try {
    const response = await fetch(cameraPath(id), { signal, headers: sceneHeaders() });
    return response.ok
      ? ((await response.json()) as components["schemas"]["BrowserCameraOffer"])
      : null;
  } catch {
    return null;
  }
}
