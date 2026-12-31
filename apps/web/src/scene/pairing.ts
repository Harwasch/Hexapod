import { consent } from "@/account/choices";
import type { components } from "@twin/contracts";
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
  await consent("recording");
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

// A new code retires the place's previous one, so two views of one place share one request.
const pending = new Map<string, Promise<Pairing>>();

export const pairing = {
  create: (name: string) => post("/places/pairing", { name }),
  renew(id: string) {
    const running = pending.get(id);
    if (running) return running;
    const request = post("/places/" + encodeURIComponent(id) + "/pairing").finally(() =>
      pending.delete(id),
    );
    pending.set(id, request);
    return request;
  },
};

/** Fired with the place id whenever this tab gets a new code, so every view shows it. */
export const PAIRED = "scene-paired";

export function keep(value: Pairing) {
  try {
    sessionStorage.setItem(KEY + value.placeId, JSON.stringify(value));
  } catch {
    // Private mode. The code still shows until the tab reloads.
  }
  window.dispatchEvent(new CustomEvent<Pairing>(PAIRED, { detail: value }));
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
export function left(value: Pick<Pairing, "expiresAt">, now = Date.now()) {
  return Math.max(0, Math.floor((Date.parse(value.expiresAt) - now) / 1000));
}

export function clock(seconds: number) {
  return String(Math.floor(seconds / 60)) + ":" + String(seconds % 60).padStart(2, "0");
}

// Segno omits the namespace for inline HTML. Restore it for a standalone
// image so cached markup never becomes active content in the operator page.
export function qrImage(svg: string) {
  const document = svg.replace(/^<svg(?![^>]*\sxmlns=)/, '<svg xmlns="http://www.w3.org/2000/svg"');
  return "data:image/svg+xml," + encodeURIComponent(document);
}

// Browser sign-in. Only the public code goes in hex://authorize.
// The browser's one-time redemption secret never appears in a URL or storage.
export type Challenge = components["schemas"]["BrowserChallenge"];
export async function browserPairing(signal: AbortSignal, pollToken?: string) {
  const response = await fetch(apiBase + "/places/pairing/browser" + (pollToken ? "/poll" : ""), {
    method: "POST",
    cache: "no-store",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(pollToken ? { pollToken } : {}),
  });
  if (!response.ok) throw new PairingError(response.status);
  return response;
}
