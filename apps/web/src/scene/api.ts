import { useSettings } from "@/state/settings";

export type Failure = "token" | "missing" | "offline";
export const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1";
export const sceneBase = (id: string) => apiBase + "/scenes/" + encodeURIComponent(id);

// UI hint only. The API checks every permission against the stored grant.
export function isBrowserSession() {
  return useSettings.getState().writeToken.trim().startsWith("hex_browser_");
}

export function sceneHeaders(): Record<string, string> {
  const token = useSettings.getState().writeToken.trim();
  return token ? { Authorization: "Bearer " + token } : {};
}

/** Pre-wake: start the idle-stopped room and scene services when a place opens.
 * Fire and forget; a failed wake changes nothing in the viewer. */
export function wakeLive(): Promise<void> {
  return fetch(apiBase + "/live/wake", { method: "POST", headers: sceneHeaders() }).then(
    () => undefined,
    () => undefined,
  );
}

export class SceneError extends Error {
  constructor(
    readonly status: number,
    readonly code?: string,
  ) {
    super("Scene unavailable");
  }

  static async from(response: Response) {
    if (response.status === 409) {
      const problem = (await response.json().catch(() => null)) as { code?: string } | null;
      return new SceneError(response.status, problem?.code);
    }
    return new SceneError(response.status);
  }
}

export async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal, cache: "no-store", headers: sceneHeaders() });
  if (!response.ok) throw await SceneError.from(response);
  return (await response.json()) as T;
}

// Local until the AgentEnabled contract from #164 lands.
interface AgentEnabled {
  enabled: boolean;
}
const agentSwitch = (id: string) => sceneBase(id) + "/agent/enabled";

export function getAgentEnabled(id: string, signal: AbortSignal) {
  return read<AgentEnabled>(agentSwitch(id), signal);
}

export async function setAgentEnabled(id: string, enabled: boolean, signal?: AbortSignal) {
  const response = await fetch(agentSwitch(id), {
    method: "PUT",
    signal,
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ enabled } satisfies AgentEnabled),
  });
  if (!response.ok) throw await SceneError.from(response);
  return (await response.json()) as AgentEnabled;
}

export function failure(error: unknown): Failure {
  if (error instanceof SceneError) {
    if (error.status === 401 || error.status === 403) return "token";
    // FastAPI rejects malformed UUIDs before looking up the scene.
    if (error.status === 404 || error.status === 422) return "missing";
  }
  return "offline";
}
