import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { RotateCcw, ScanLine, Trash2 } from "lucide-react";
import { daysLeft, trash, UNDO_KEY } from "./trash";
import { Confirm, Undo } from "./Confirm";
// Accounts mount. Leave legacy place controls alone with the switch off.
import { usePlaceAccess } from "../account/places";
import { PlaceMenu } from "./PlaceMenu";
import { markVisit, watchStarts } from "./follow";
import { NewPlace } from "./Pairing";
import { loadRoomView, prefetchPlace } from "./prefetch";
import { CardCover } from "./CardCover";
import { removeCard } from "./cardCache";
import { remembered } from "./remembered";
import type { Capture, SiteSummary } from "@twin/contracts";
import { apiBase, failure, isBrowserSession, read, sceneBase, type Failure } from "./api";
import type { Snapshot } from "./store";
import { ExistingPlaces } from "./SignIn";

type Scene = Snapshot["scene"] & { deletedAt?: string | null; restoreUntil?: string | null };
const date = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

/**
 * How long a pointer rests on a card before its place is read (ms). Passing over cards on the
 * way to another must not download each one's snapshot; a click comes later than this.
 */
export const HOVER_INTENT_MS = 120;

function useIntent() {
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  return useMemo(
    () => ({
      rest(id: string) {
        clearTimeout(timer.current);
        timer.current = setTimeout(() => prefetchPlace(id), HOVER_INTENT_MS);
      },
      leave() {
        clearTimeout(timer.current);
      },
    }),
    [],
  );
}

/** The list's title, the same while loading, so nothing moves when the cards arrive. */
function Head({ children }: { children?: ReactNode }) {
  return (
    <div className="scene-head">
      <h1>
        <span className="logo">
          <ScanLine />
        </span>
        Places
      </h1>
      {children}
    </div>
  );
}

/** Placeholder cards while the list loads, in the cards' own shape. */
function Skeleton() {
  return (
    <>
      <Head />
      <ul className="scene-cards" role="status" aria-label="Loading places">
        {[0, 1, 2].map((i) => (
          <li key={i} className="scene-skeleton">
            <div className="scene-thumbnail">
              <span className="scene-cover loading" />
            </div>
            <div className="scene-meta">
              <i />
              <i />
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

interface RosterRow {
  id: string;
  captureId?: string | null;
}

async function thumbnails(scenes: RosterRow[], signal: AbortSignal) {
  const wanted = new Set(scenes.flatMap((s) => (s.captureId ? [s.captureId] : [])));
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

function useActive(
  enabled: boolean,
  onLive: (rows: Scene[]) => void,
  onFailure: (failure: Failure) => void,
) {
  const [active, setActive] = useState<string[]>();
  useEffect(() => {
    if (!enabled) return;
    let request: AbortController | undefined;
    let starts: AbortController | undefined;
    let timer: number | undefined;
    // Bound the initial wait for presence even if discovery stalls.
    const grace = window.setTimeout(() => setActive((ids) => ids ?? []), 1500);
    let wasLive = false;
    async function poll() {
      const { signal } = (request = new AbortController());
      try {
        const ids = await read<string[]>(apiBase + "/scenes/active", signal);
        if (signal.aborted) return;
        // Presence is authoritative even if refreshing the place revisions fails.
        setActive(ids);
        // Read once more on the falling edge to pick up the last stopped revision.
        if (ids.length || wasLive) {
          wasLive = true;
          // A first scan can create the place. A parked phone can start a new visit.
          const rows = await read<Scene[]>(apiBase + "/scenes", signal);
          if (signal.aborted) return;
          wasLive = ids.length > 0;
          onLive(rows);
          const recording = rows.find(
            (row) => ids.includes(row.id) && row.scanId && !row.stoppedAt && !row.deletedAt,
          );
          if (recording?.scanId && markVisit(recording.id, recording.scanId))
            location.hash = encodeURIComponent(recording.id);
        }
      } catch (error) {
        if (signal.aborted) return;
        if (failure(error) === "token") return onFailure("token");
        // Discovery can be down while recorded scenes are still available.
        setActive((ids) => ids ?? []);
      }
      if (!signal.aborted) timer = window.setTimeout(poll, 5000);
    }
    function stop() {
      starts?.abort();
      request?.abort();
      window.clearTimeout(timer);
    }
    function visibility() {
      stop();
      if (document.hidden) return;
      const { signal } = (starts = new AbortController());
      watchStarts(
        signal,
        () => read(apiBase + "/scenes/starts", signal),
        (id) => {
          prefetchPlace(id);
          location.hash = encodeURIComponent(id);
        },
      );
      void poll();
    }
    visibility();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      stop();
      window.clearTimeout(grace);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [enabled, onLive, onFailure]);
  return active;
}

export function SceneIndex({ onFailure }: { onFailure: (failure: Failure) => void }) {
  const { edit, catalog } = usePlaceAccess();
  const [scenes, setScenes] = useState(() => remembered.scenes as Scene[] | undefined);
  const [images, setImages] = useState(new Map<string, string>());
  const [simulated, setSimulated] = useState(() => remembered.simulated);
  useEffect(() => {
    if (scenes) remembered.scenes = scenes;
    remembered.simulated = simulated;
  }, [scenes, simulated]);

  const updateRows = useCallback((rows: Scene[]) => {
    const next = rows
      .filter((row) => !row.deletedAt)
      .sort(
        (a, b) => Date.parse(b.updatedAt ?? b.createdAt) - Date.parse(a.updatedAt ?? a.createdAt),
      );
    const ids = new Set(next.map((row) => row.id));
    for (const row of (remembered.scenes ?? []) as Scene[]) {
      if (!ids.has(row.id)) void removeCard(row.id);
    }
    setScenes((current) =>
      current?.length === next.length &&
      current.every((row, i) => {
        const other = next[i];
        return (
          row.id === other?.id &&
          row.scanId === other.scanId &&
          row.stoppedAt === other.stoppedAt &&
          row.name === other.name &&
          row.mergedInto === other.mergedInto &&
          row.visitCount === other.visitCount &&
          row.version === other.version &&
          row.captureId === other.captureId &&
          row.thumbnailVersion === other.thumbnailVersion
        );
      })
        ? current
        : next,
    );
  }, []);
  const active = useActive(!!scenes, updateRows, onFailure);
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
    if (!edit) return;
    void trash
      .deleted<Scene>(controller.signal)
      .then((rows) => {
        if (controller.signal.aborted) return;
        for (const row of rows) void removeCard(row.id);
        setDeleted(rows);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [generation, edit]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      const rows = await read<Scene[]>(apiBase + "/scenes", signal);
      if (!signal.aborted) updateRows(rows);
    }
    void load().catch((error: unknown) => {
      if (!signal.aborted) onFailure(failure(error));
    });
    return () => controller.abort();
  }, [onFailure, generation, updateRows]);
  const any = !!scenes?.length;
  const intent = useIntent();
  useEffect(() => {
    // Opening a place is what this page is for: fetch the place view's code once it is idle.
    if (!any) return;
    const warm = () => void loadRoomView().catch(() => undefined);
    // Safari has no idle callback.
    if (typeof (window as Partial<Window>).requestIdleCallback !== "function") {
      const timer = setTimeout(warm, 200);
      return () => clearTimeout(timer);
    }
    const handle = window.requestIdleCallback(warm);
    return () => window.cancelIdleCallback(handle);
  }, [any]);
  // Keep roster reads independent of incoming frames of a recording.
  const roster = JSON.stringify(
    scenes?.map(({ id, captureId, thumbnailVersion }) => ({
      id,
      captureId: thumbnailVersion ? null : captureId,
    })),
  );
  useEffect(() => {
    if (!roster) return;
    const controller = new AbortController();
    const { signal } = controller;
    const rows = JSON.parse(roster) as RosterRow[];
    async function details() {
      if (catalog)
        void thumbnails(rows, signal)
          .then((next) => {
            if (!signal.aborted) setImages(next);
          })
          .catch(() => {
            // The public catalog is optional. Keep the plain tiles.
          });
      // Simulation is recorded per sensor. Bound roster requests independently of room size.
      const queue = rows.values();
      async function rosters() {
        for (const { id } of queue) {
          if (signal.aborted) return;
          const sensors = await read<Snapshot["sensors"]>(sceneBase(id) + "/sensors", signal);
          if (!signal.aborted && sensors.some((sensor) => sensor.simulated))
            setSimulated((current) => new Set(current).add(id));
        }
      }
      await Promise.all(Array.from({ length: Math.min(rows.length, 4) }, rosters));
    }
    void details().catch((error: unknown) => {
      if (!signal.aborted && failure(error) === "token") onFailure("token");
    });
    return () => controller.abort();
  }, [onFailure, roster, catalog]);

  if (!scenes) return <Skeleton />;
  const extras = edit && (
    <>
      {deleting && (
        <Confirm
          title={"Delete " + deleting.name + "?"}
          onClose={() => setDeleting(undefined)}
          onConfirm={async () => {
            await trash.place(deleting.id);
            void removeCard(deleting.id);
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
        <h1 className="scene-prompt">
          <ScanLine aria-hidden />
          No places
        </h1>
        <ExistingPlaces linked={reload} />
        <div className="scene-new">{edit && !isBrowserSession() && <NewPlace />}</div>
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
      <Head>{edit && !isBrowserSession() && <NewPlace />}</Head>
      <ul className="scene-cards">
        {places.map((scene) => {
          const updated = scene.updatedAt ?? scene.createdAt;
          const live = active?.includes(scene.id);
          return (
            <li key={scene.id}>
              <a
                href={"scene.html#" + encodeURIComponent(scene.id)}
                // Intent: a pointer resting on the card, a press, or keyboard focus.
                onPointerEnter={() => intent.rest(scene.id)}
                onPointerLeave={() => intent.leave()}
                onPointerDown={() => prefetchPlace(scene.id)}
                onFocus={() => prefetchPlace(scene.id)}
              >
                <div className="scene-thumbnail">
                  <CardCover
                    live={live}
                    scene={scene}
                    fallback={scene.captureId ? images.get(scene.captureId) : undefined}
                  />
                  {live && (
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
              <PlaceMenu name={scene.name} onDelete={edit ? () => setDeleting(scene) : undefined} />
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
