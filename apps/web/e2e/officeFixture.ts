import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { resolve } from "node:path";
import { gunzipSync } from "node:zlib";
import type { Page } from "@playwright/test";
import type { Element, Snapshot } from "../src/scene/store";

/**
 * A read-only copy of the real Office place (one corner of a room, scanned
 * 2026-12-23), kept outside the repo. Specs that need it skip without it.
 */
export const OFFICE_DUMP =
  process.env.OFFICE_DUMP ??
  resolve(homedir(), ".cache/live-reality-tools/tmp/office/office.jsonl.gz");
export const hasOffice = () => existsSync(OFFICE_DUMP);

type Row = Record<string, unknown>;
const camel: Record<string, string> = {
  class_name: "class",
  evidence_refs: "evidenceRefs",
  device_ms: "deviceMs",
  received_ms: "receivedMs",
};

/** A bytea cell: Postgres hex text (`\\x...`) or a `{ $b64 }` object. */
function bytes(content: unknown) {
  return typeof content === "string"
    ? Buffer.from(content.replace(/^\\x/, ""), "hex")
    : Buffer.from((content as { $b64: string }).$b64, "base64");
}

/** The place's head as the API resolves it: latest version per id, removes dropped. */
export function office() {
  const lines = gunzipSync(readFileSync(OFFICE_DUMP)).toString("utf8").split("\n");
  const rows: Record<string, Row[]> = {};
  for (const line of lines) {
    if (!line) continue;
    const { table, row } = JSON.parse(line) as { table: string; row?: Row };
    if (row) (rows[table] ??= []).push(row);
  }
  const last = new Map<string, { version: number; op: string }>();
  for (const r of rows.scene_versions ?? []) {
    const id = r.element_id as string | null;
    if (id && (last.get(id)?.version ?? 0) < (r.version as number))
      last.set(id, { version: r.version as number, op: r.op as string });
  }
  const elements: Element[] = [];
  for (const r of rows.scene_elements ?? []) {
    const id = r.id as string;
    if (last.get(id)?.op !== "upsert" || last.get(id)?.version !== r.version) continue;
    const data = Object.fromEntries(
      Object.entries(r.data as Row).map(([k, v]) => [camel[k] ?? k, v]),
    );
    elements.push({
      ...data,
      version: r.version,
      createdAt: r.created_at,
      supersededAt: null,
    } as unknown as Element);
  }
  const previews = new Map<number, Buffer>();
  for (const r of rows.scene_previews ?? []) previews.set(r.version as number, bytes(r.content));
  const raw = rows.scenes![0]!;
  const scene = {
    id: raw.id as string,
    name: raw.name as string,
    createdAt: raw.created_at as string,
    version: raw.version as number,
    stoppedAt: null,
  } as unknown as Snapshot["scene"];
  return { scene, elements, previews };
}

/** Serve the Office place to the viewer with a silent room. */
export async function serveOffice(page: Page, keep: (e: Element) => boolean = () => true) {
  const { scene, elements, previews } = office();
  const shown = elements.filter(keep);
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(){}
    async connect(){}
    async disconnect(){}
  }`,
    }),
  );
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const version = /\/previews\/(\d+)$/.exec(path)?.[1];
    if (version) {
      const body = previews.get(Number(version));
      return body
        ? route.fulfill({ body, contentType: "application/octet-stream" })
        : route.fulfill({ status: 404, json: {} });
    }
    if (path.endsWith("/lod")) return route.fulfill({ status: 404, json: {} });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements: shown, events: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith("/live/wake")) return route.fulfill({ json: {} });
    return route.fulfill({ json: scene });
  });
  return { scene, elements: shown };
}
