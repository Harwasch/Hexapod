import { useSettings } from "@/state/settings";

interface SceneLink {
  id: string;
  name: string;
  createdAt: string;
}

/** Scene discovery is optional on both public scan pages. */
export async function listScenes(captureId?: string): Promise<SceneLink[]> {
  const token = useSettings.getState().writeToken.trim();
  if (!token && import.meta.env.PROD) return [];
  const base = import.meta.env.VITE_API_BASE_URL ?? "";
  const query = captureId ? "?captureId=" + encodeURIComponent(captureId) : "";
  const response = await fetch(base + "/api/v1/scenes" + query, {
    headers: token ? { Authorization: "Bearer " + token } : {},
    cache: "no-store",
  });
  return response.ok ? ((await response.json()) as SceneLink[]) : [];
}
