import { apiBase, sceneHeaders } from "./api";

/**
 * Pairing a phone with a place (docs/live-protocol.md v1.8).
 *
 * - POST /places/pairing {name}  → a new phone place and its code
 * - POST /places/{id}/pairing    → a fresh code for a phone place (409 for an operator place)
 *
 * The code lives ten minutes and works once. The phone scans `qrSvg` (or types `code`).
 * A fresh code is kept for the length of the tab so a reload shows the same one.
 */
export interface Pairing {
  placeId: string;
  name: string;
  code: string;
  link: string;
  expiresAt: string;
  qrSvg: string;
}

const KEY = "scene-pairing:";

export class PairingError extends Error {
  constructor(readonly status: number) {
    super("Pairing unavailable");
  }
}

async function post(path: string, body?: unknown): Promise<Pairing> {
  const response = await fetch(apiBase + path, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...sceneHeaders() },
    body: body === undefined ? null : JSON.stringify(body),
  });
  if (!response.ok) throw new PairingError(response.status);
  const pairing = (await response.json()) as Pairing;
  keep(pairing);
  return pairing;
}

export const pairing = {
  create: (name: string) => post("/places/pairing", { name }),
  renew: (id: string) => post("/places/" + encodeURIComponent(id) + "/pairing"),
};

export function keep(value: Pairing) {
  try {
    sessionStorage.setItem(KEY + value.placeId, JSON.stringify(value));
  } catch {
    // Private mode. The code still shows until the tab reloads.
  }
}

/** The unexpired code this tab made for a place, if any. */
export function kept(id: string, now = Date.now()): Pairing | undefined {
  try {
    const raw = sessionStorage.getItem(KEY + id);
    const value = raw ? (JSON.parse(raw) as Pairing) : undefined;
    return value && left(value, now) > 0 ? value : undefined;
  } catch {
    return undefined;
  }
}

/** Whole seconds until the code expires. */
export function left(value: Pairing, now = Date.now()) {
  return Math.max(0, Math.floor((Date.parse(value.expiresAt) - now) / 1000));
}

export function clock(seconds: number) {
  return String(Math.floor(seconds / 60)) + ":" + String(seconds % 60).padStart(2, "0");
}
