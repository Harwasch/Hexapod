import { apiBase, sceneBase, sceneHeaders } from "./api";

/**
 * Proposed soft-delete endpoints (server worker, R13). The owner deletes a
 * place or one scan. Deleting a place cascades to its scans, sensors,
 * revisions and previews. Everything stays restorable for seven days, then
 * the server purges it. Only the owner's credential may call these.
 *
 * - DELETE /scenes/{id}                      → Trashed
 * - POST   /scenes/{id}/restore              → 200
 * - DELETE /scenes/{id}/scans/{scanId}       → Trashed
 * - POST   /scenes/{id}/scans/{scanId}/restore → 200
 * - GET    /scenes?deleted=true              → rows with `deletedAt` and `restoreUntil`
 */
export interface Trashed {
  deletedAt: string;
  restoreUntil: string;
}
export const RESTORE_DAYS = 7;
export const UNDO_KEY = "scene-undo";

async function call(path: string, method: "DELETE" | "POST") {
  const response = await fetch(path, { method, headers: sceneHeaders() });
  if (!response.ok) throw Error(response.status === 403 ? "Owner only" : "Failed");
  const text = await response.text();
  return (text ? JSON.parse(text) : {}) as Partial<Trashed>;
}
const scan = (id: string, scanId: string) => sceneBase(id) + "/scans/" + encodeURIComponent(scanId);
export const trash = {
  place: (id: string) => call(sceneBase(id), "DELETE"),
  restorePlace: (id: string) => call(sceneBase(id) + "/restore", "POST"),
  scan: (id: string, scanId: string) => call(scan(id, scanId), "DELETE"),
  restoreScan: (id: string, scanId: string) => call(scan(id, scanId) + "/restore", "POST"),
  async deleted<T extends { deletedAt?: string | null }>(signal: AbortSignal): Promise<T[]> {
    const response = await fetch(apiBase + "/scenes?deleted=true", {
      signal,
      cache: "no-store",
      headers: sceneHeaders(),
    });
    if (!response.ok) return [];
    const rows = (await response.json()) as T[];
    // An older server ignores the filter and lists live places.
    return rows.filter((row) => !!row.deletedAt);
  },
};

/** Days left to restore, for the restore entry. */
export function daysLeft(row: { deletedAt?: string | null; restoreUntil?: string | null }) {
  const until = row.restoreUntil
    ? Date.parse(row.restoreUntil)
    : Date.parse(row.deletedAt ?? "") + RESTORE_DAYS * 86400000;
  return Math.max(0, Math.ceil((until - Date.now()) / 86400000));
}
