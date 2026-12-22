import { useCallback, useEffect, useState } from "react";
import { RotateCcw, ScanLine, Trash2 } from "lucide-react";
import { daysLeft, trash, UNDO_KEY } from "./trash";
import { Confirm, Undo } from "./Confirm";
import { NewPlace } from "./Pairing";
import type { Capture, SiteSummary } from "@twin/contracts";
import { apiBase, failure, read, sceneHeaders, sceneBase, type Failure } from "./api";
import type { Snapshot } from "./store";

type Scene = Snapshot["scene"] & { deletedAt?: string | null; restoreUntil?: string | null };
const date = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

function Cover({ scene, fallback }: { scene: Scene; fallback?: string | undefined }) {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!scene.thumbnailVersion) return;
    let objectURL: string | undefined;
    const controller = new AbortController();
    void fetch(sceneBase(scene.id) + "/thumbnail/" + String(scene.thumbnailVersion), {
      headers: sceneHeaders(),
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) return;
        const blob = await response.blob();
        if (controller.signal.aborted) return;
        objectURL = URL.createObjectURL(blob);
        setUrl(objectURL);
      })
      .catch(() => undefined);
    return () => {
      controller.abort();
      if (objectURL) URL.revokeObjectURL(objectURL);
    };
  }, [scene.id, scene.thumbnailVersion]);
  return url || fallback ? (
    <img
      src={url ?? fallback}
      alt=""
      loading="lazy"
      onError={(event) => {
        event.currentTarget.hidden = true;
      }}
    />
  ) : null;
}

async function thumbnails(scenes: Scene[], signal: AbortSignal) {
  const wanted = new Set(
    scenes.flatMap((s) => (s.captureId && !s.thumbnailVersion ? [s.captureId] : [])),
  );
  const images = new Map<string, string>();
  if (!wanted.size) return images;
  const sites = await read<SiteSummary[]>(apiBase + "/sites", signal);
  const urls = new Map(sites.map((site) => [site.id, site.thumbnailUrl]));
  for (let offset = 0; wanted.size; offset += 200) {
    const captures = await read<Capture[]>(
      apiBase + "/captures?limit=200&offset=" + String(offset),
      signal,
    );
    for (const capture of captures) {
      if (!wanted.delete(capture.id)) continue;
      const url = capture.siteId && urls.get(capture.siteId);
      if (url) images.set(capture.id, url);
    }
    if (captures.length < 200) break;
  }
  return images;
}

function useActive(enabled: boolean, onFailure: (failure: Failure) => void) {
  const [active, setActive] = useState<string[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let request: AbortController | undefined;
    let timer: number | undefined;
    async function poll() {
      const { signal } = (request = new AbortController());
      try {
        const ids = await read<string[]>(apiBase + "/scenes/active", signal);
        if (!signal.aborted) setActive(ids);
      } catch (error) {
        if (signal.aborted) return;
        if (failure(error) === "token") return onFailure("token");
        // Discovery can be down while recorded scenes are still available.
        setActive([]);
      }
      if (!signal.aborted) timer = window.setTimeout(poll, 5000);
    }
    function stop() {
      request?.abort();
      window.clearTimeout(timer);
    }
    function visibility() {
      stop();
      if (!document.hidden) void poll();
    }
    visibility();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [enabled, onFailure]);
  return active;
}

export function SceneIndex({ onFailure }: { onFailure: (failure: Failure) => void }) {
  const [scenes, setScenes] = useState<Scene[]>();
  const [images, setImages] = useState(new Map<string, string>());
  const [simulated, setSimulated] = useState(new Set<string>());
  const active = useActive(!!scenes?.length, onFailure);
  const [deleting, setDeleting] = useState<Scene>();
  const [deleted, setDeleted] = useState<Scene[]>([]);
  const [undo, setUndo] = useState<Scene | undefined>(() => {
    const raw = sessionStorage.getItem(UNDO_KEY);
    sessionStorage.removeItem(UNDO_KEY);
    try {
      return raw ? (JSON.parse(raw) as Scene) : undefined;
    } catch {
      return undefined;
    }
  });
  const [generation, setGeneration] = useState(0);
  const reload = useCallback(() => setGeneration((n) => n + 1), []);
  const clearUndo = useCallback(() => setUndo(undefined), []);
  useEffect(() => {
    const controller = new AbortController();
    void trash
      .deleted<Scene>(controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted) setDeleted(rows);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [generation]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      const rows = (await read<Scene[]>(apiBase + "/scenes", signal)).filter(
        (row) => !row.deletedAt,
      );
      if (signal.aborted) return;
      setScenes(
        rows.sort(
          (a, b) => Date.parse(b.updatedAt ?? b.createdAt) - Date.parse(a.updatedAt ?? a.createdAt),
        ),
      );
      void thumbnails(rows, signal)
        .then(setImages)
        .catch(() => {
          // The public catalog is optional. Keep the plain tiles.
        });
      // Simulation is recorded per sensor. Bound roster requests independently of room size.
      const queue = rows.values();
      async function rosters() {
        for (const { id } of queue) {
          if (signal.aborted) return;
          const sensors = await read<Snapshot["sensors"]>(sceneBase(id) + "/sensors", signal);
          if (sensors.some((sensor) => sensor.simulated))
            setSimulated((current) => new Set(current).add(id));
        }
      }
      await Promise.all(Array.from({ length: Math.min(rows.length, 4) }, rosters));
    }
    void load().catch((error: unknown) => {
      if (!signal.aborted) onFailure(failure(error));
    });
    return () => controller.abort();
  }, [onFailure, generation]);

  if (!scenes) return <div className="scene-status">Connecting…</div>;
  const extras = (
    <>
      {deleting && (
        <Confirm
          title={"Delete " + deleting.name + "?"}
          onClose={() => setDeleting(undefined)}
          onConfirm={async () => {
            await trash.place(deleting.id);
            setScenes((rows) => rows?.filter((row) => row.id !== deleting.id));
            setUndo(deleting);
            reload();
          }}
        />
      )}
      {undo && (
        <Undo
          onDone={clearUndo}
          onUndo={async () => {
            await trash.restorePlace(undo.id);
            reload();
          }}
        />
      )}
      {deleted.length > 0 && (
        <details className="scene-deleted">
          <summary>
            <Trash2 />
            {deleted.length}
          </summary>
          {deleted.map((row) => (
            <div key={row.id}>
              <span>{row.name}</span>
              <small>{daysLeft(row)} d</small>
              <button
                aria-label={"Restore " + row.name}
                onClick={() => void trash.restorePlace(row.id).then(reload)}
              >
                <RotateCcw />
              </button>
            </div>
          ))}
        </details>
      )}
    </>
  );
  if (!scenes.length)
    return (
      <>
        <h1 className="scene-prompt">No places</h1>
        <div className="scene-new">
          <NewPlace />
        </div>
        {extras}
      </>
    );
  const ids = new Set(scenes.map((row) => row.id));
  const archives = new Map<string, Scene[]>();
  const places = scenes.filter((row) => {
    if (!row.mergedInto || !ids.has(row.mergedInto)) return true;
    const visits = archives.get(row.mergedInto) ?? [];
    visits.push(row);
    archives.set(row.mergedInto, visits);
    return false;
  });
  return (
    <>
      <div className="scene-head">
        <h1>
          <span className="logo">
            <ScanLine />
          </span>
          Places
        </h1>
        <NewPlace />
      </div>
      <ul className="scene-cards">
        {places.map((scene) => {
          const updated = scene.updatedAt ?? scene.createdAt;
          return (
            <li key={scene.id}>
              <a href={"scene.html#" + encodeURIComponent(scene.id)}>
                <div className="scene-thumbnail">
                  <Cover
                    scene={scene}
                    fallback={scene.captureId ? images.get(scene.captureId) : undefined}
                  />
                  {active.includes(scene.id) && (
                    <span className="scene-live">
                      <i />
                      Live
                    </span>
                  )}
                </div>
                <div className="scene-meta">
                  <h2>{scene.name}</h2>
                  {simulated.has(scene.id) && <small>Simulated</small>}
                  <time dateTime={updated}>{date.format(new Date(updated))}</time>
                  {!!scene.visitCount && (
                    <small>
                      {scene.visitCount} {scene.visitCount === 1 ? "visit" : "visits"}
                    </small>
                  )}
                </div>
              </a>
              <button
                className="scene-delete"
                aria-label={"Delete " + scene.name}
                onClick={() => setDeleting(scene)}
              >
                <Trash2 />
              </button>
              {archives.has(scene.id) && (
                <details className="merged-visits">
                  <summary>Merged visits</summary>
                  {archives.get(scene.id)?.map((visit) => (
                    <a key={visit.id} href={"scene.html#" + encodeURIComponent(visit.id)}>
                      {visit.name} · {date.format(new Date(visit.createdAt))}
                    </a>
                  ))}
                </details>
              )}
            </li>
          );
        })}
      </ul>
      {extras}
    </>
  );
}
