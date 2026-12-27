import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import { History, RotateCcw, Trash2, X } from "lucide-react";
import { daysLeft, trash, UNDO_KEY } from "./trash";
import { Confirm, Undo } from "./Confirm";
import { PlaceMenu } from "./PlaceMenu";
import { markVisit, watchStarts } from "./follow";
import { NewPlace } from "./Pairing";
import { loadRoomView, prefetchPlace } from "./prefetch";
import { remembered, rememberCover } from "./remembered";
import type { Capture, SiteSummary } from "@twin/contracts";
import {
  apiBase,
  failure,
  isBrowserSession,
  read,
  sceneHeaders,
  sceneBase,
  type Failure,
} from "./api";
import type { Snapshot } from "./store";
import { ExistingPlaces } from "./SignIn";
import { Slab } from "./Slab";
import { TopBar } from "./TopBar";
import { assignColours, paint, type Colour } from "./colours";
import { useDrawMiniature, useMiniature } from "./miniatures";

type Scene = Snapshot["scene"] & { deletedAt?: string | null; restoreUntil?: string | null };
const date = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

/** The place's stored photo: its object URL, or undefined when there is none. */
function usePhoto(scene: Scene, fallback?: string) {
  const key = scene.thumbnailVersion ? scene.id + ":" + String(scene.thumbnailVersion) : "";
  // A thumbnail revision never changes: one read per tab, shown at once on every later visit.
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!key || remembered.covers.has(key)) return;
    let live = true;
    void readCover(key, sceneBase(scene.id) + "/thumbnail/" + String(scene.thumbnailVersion)).then(
      (found) => {
        if (live) setUrl(found ?? undefined);
      },
    );
    return () => {
      live = false;
    };
  }, [key, scene.id, scene.thumbnailVersion]);
  return (key ? remembered.covers.get(key) : undefined) ?? url ?? fallback;
}

/** The place's miniature; its photo until there is a surface to draw; else an empty floor. */
function Cover({ mini, photo }: { mini: string | null | undefined; photo?: string | undefined }) {
  const [broken, setBroken] = useState<string>();
  const src = mini ?? photo;
  if (!src || src === broken)
    return (
      <span className={"scene-cover" + (mini === undefined ? " loading" : "")}>
        <Slab />
      </span>
    );
  return (
    <img
      className={mini ? "mini" : "photo"}
      src={src}
      alt=""
      draggable={false}
      onError={() => setBroken(src)}
    />
  );
}

const reading = new Map<string, Promise<string | null>>();
/** One read per thumbnail revision, shared by every card that shows it; null when none. */
function readCover(key: string, path: string) {
  let read = reading.get(key);
  if (!read) {
    read = fetch(path, { headers: sceneHeaders() })
      .then(async (response) => (response.ok ? rememberCover(key, await response.blob()) : null))
      .catch(() => null)
      .finally(() => reading.delete(key));
    reading.set(key, read);
  }
  return read;
}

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

/** An empty floor while the list loads, with the dock's own shape under it. */
function Skeleton({ account }: { account?: ReactNode }) {
  return (
    <>
      <TopBar>{account}</TopBar>
      <h1 className="sr-only">Places</h1>
      <div className="blank" role="status" aria-label="Loading places">
        <span className="scene-cover loading">
          <Slab />
        </span>
      </div>
    </>
  );
}

/** One place: its colour fills the screen, its model stands on it. The whole slide opens it. */
function Slide({
  scene,
  colour,
  current,
  live,
  simulated,
  fallback,
  intent,
}: {
  scene: Scene;
  colour: Colour;
  current: boolean;
  live: boolean;
  simulated: boolean;
  fallback?: string | undefined;
  intent: ReturnType<typeof useIntent>;
}) {
  useDrawMiniature(scene.id, scene.updatedAt ?? scene.createdAt, live, !scene.version);
  const drawn = useMiniature(scene.id);
  // A place nobody has scanned has nothing to wait for.
  const mini = scene.version ? drawn : null;
  const photo = usePhoto(scene, fallback);
  return (
    <li aria-current={current || undefined} style={{ background: colour.field, color: colour.ink }}>
      <a
        href={"scene.html#" + encodeURIComponent(scene.id)}
        // Only the slide on screen takes the Tab key; the dock reaches the others.
        tabIndex={current ? undefined : -1}
        // Intent: a pointer resting on the place, a press, or keyboard focus.
        onPointerEnter={() => intent.rest(scene.id)}
        onPointerLeave={() => intent.leave()}
        onPointerDown={() => prefetchPlace(scene.id)}
        onFocus={() => prefetchPlace(scene.id)}
      >
        <span className="scene-thumbnail">
          <Cover mini={mini} photo={photo} />
        </span>
        <span className="scene-meta">
          {(live || simulated) && (
            <span className="marks">
              {live && (
                <span className="scene-live">
                  <i className="red pulse" />
                  Live
                </span>
              )}
              {simulated && <small>Simulated</small>}
            </span>
          )}
          <h2>{scene.name}</h2>
        </span>
      </a>
    </li>
  );
}

/** A place in the dock: the same picture, small. */
function Stop({
  scene,
  colour,
  current,
  live,
  fallback,
  onClick,
}: {
  scene: Scene;
  colour: Colour;
  current: boolean;
  live: boolean;
  fallback?: string | undefined;
  onClick: () => void;
}) {
  const drawn = useMiniature(scene.id);
  // A place nobody has scanned has nothing to wait for.
  const mini = scene.version ? drawn : null;
  const photo = usePhoto(scene, fallback);
  const at = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (current) at.current?.scrollIntoView?.({ inline: "nearest", block: "nearest" });
  }, [current]);
  return (
    <button
      ref={at}
      aria-label={scene.name}
      title={scene.name}
      aria-current={current || undefined}
      style={{ "--tile": colour.field, "--tile-ink": colour.ink } as CSSProperties}
      onClick={onClick}
    >
      <Cover mini={mini} photo={photo} />
      {live && <i className="red" />}
    </button>
  );
}

/** Deleted places, for as long as they can come back. */
function Deleted({
  rows,
  restored,
  close,
}: {
  rows: Scene[];
  restored: () => void;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!ref.current?.open) ref.current?.showModal?.();
  }, []);
  return (
    <dialog ref={ref} className="scene-confirm scene-deleted" aria-label="Deleted" onCancel={close}>
      <div className="sheet-head">
        <h2>Deleted</h2>
        <button aria-label="Close" onClick={close}>
          <X />
        </button>
      </div>
      {rows.map((row) => (
        <div key={row.id} className="deleted-row">
          <span>{row.name}</span>
          <small>{daysLeft(row)} days left</small>
          <button
            aria-label={"Restore " + row.name}
            onClick={() => void trash.restorePlace(row.id).then(restored)}
          >
            <RotateCcw />
            Restore
          </button>
        </div>
      ))}
    </dialog>
  );
}

/** Which slide is on screen. Follows the finger, the dock, and the arrow keys. */
function usePager(ids: string[]) {
  const ref = useRef<HTMLUListElement>(null);
  const [current, setCurrent] = useState(() => remembered.current);
  const index = Math.max(0, ids.indexOf(current ?? ""));
  const at = ids[index];
  const count = ids.length;
  const order = ids.join();
  const go = useCallback((to: number, behavior: ScrollBehavior = "smooth") => {
    const list = ref.current;
    list?.scrollTo?.({ left: to * list.clientWidth, behavior });
  }, []);
  // The list re-sorts as places change, and the window resizes: stay on the same place.
  useLayoutEffect(() => {
    const stay = () => go(index, "instant");
    stay();
    window.addEventListener("resize", stay);
    return () => window.removeEventListener("resize", stay);
    // Only when the order changes: a swipe moves the index by itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order, go]);
  useEffect(() => {
    remembered.current = at;
  }, [at]);
  useEffect(() => {
    function key(event: KeyboardEvent) {
      const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      if (!step || event.metaKey || event.altKey || document.querySelector("dialog[open]")) return;
      if (event.target instanceof HTMLInputElement) return;
      event.preventDefault();
      go(Math.min(count - 1, Math.max(0, index + step)));
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [index, count, go]);
  const onScroll = () => {
    const list = ref.current;
    if (!list?.clientWidth) return;
    setCurrent(ids[Math.round(list.scrollLeft / list.clientWidth)]);
  };
  return { ref, index, go, onScroll };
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

function useActive(
  enabled: boolean,
  onLive: (rows: Scene[]) => void,
  onFailure: (failure: Failure) => void,
) {
  const [active, setActive] = useState<string[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let request: AbortController | undefined;
    let starts: AbortController | undefined;
    let timer: number | undefined;
    async function poll() {
      const { signal } = (request = new AbortController());
      try {
        const ids = await read<string[]>(apiBase + "/scenes/active", signal);
        if (signal.aborted) return;
        setActive(ids);
        if (ids.length) {
          // A first scan can create the place. A parked phone can start a new visit.
          const rows = await read<Scene[]>(apiBase + "/scenes", signal);
          if (signal.aborted) return;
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
        setActive([]);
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
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [enabled, onLive, onFailure]);
  return active;
}

export function SceneIndex({
  onFailure,
  account,
}: {
  onFailure: (failure: Failure) => void;
  /** Sign in, or the account's menu. */
  account?: ReactNode;
}) {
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
    // Do not refetch the entire roster for every new frame of the same visit.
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
          !!row.thumbnailVersion === !!other.thumbnailVersion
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
  useEffect(() => {
    if (!scenes) return;
    const controller = new AbortController();
    const { signal } = controller;
    const rows = scenes;
    async function details() {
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
    void details().catch((error: unknown) => {
      if (!signal.aborted && failure(error) === "token") onFailure("token");
    });
    return () => controller.abort();
  }, [onFailure, scenes]);

  const { places, archives, colour } = useMemo(() => {
    const rows = scenes ?? [];
    const ids = new Set(rows.map((row) => row.id));
    const archives = new Map<string, Scene[]>();
    const places = rows.filter((row) => {
      if (!row.mergedInto || !ids.has(row.mergedInto)) return true;
      const visits = archives.get(row.mergedInto) ?? [];
      visits.push(row);
      archives.set(row.mergedInto, visits);
      return false;
    });
    return { places, archives, colour: assignColours(places, !!scenes) };
  }, [scenes]);
  const { ref: list, index, go, onScroll } = usePager(places.map((row) => row.id));
  const place = places[index];
  const field = place && colour(place.id);
  useEffect(() => paint(field), [field]);
  const [showDeleted, setShowDeleted] = useState(false);

  if (!scenes) return <Skeleton account={account} />;
  const deletedItem = deleted.length > 0 && (
    <button onClick={() => setShowDeleted(true)}>
      <History />
      Deleted <b>{deleted.length}</b>
    </button>
  );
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
      {showDeleted && deleted.length > 0 && (
        <Deleted rows={deleted} restored={reload} close={() => setShowDeleted(false)} />
      )}
    </>
  );
  const scoped = isBrowserSession();
  if (!place)
    return (
      <>
        <TopBar>
          {deletedItem && (
            <button className="ic" aria-label="Deleted" onClick={() => setShowDeleted(true)}>
              <Trash2 />
            </button>
          )}
          {account}
        </TopBar>
        <div className="blank">
          <Slab />
          <h1>{scoped ? "No places" : "First place"}</h1>
          {!scoped && <NewPlace />}
          <ExistingPlaces linked={reload} />
        </div>
        {extras}
      </>
    );
  const image = (scene: Scene) => (scene.captureId ? images.get(scene.captureId) : undefined);
  return (
    <>
      <TopBar>
        <PlaceMenu key={place.id} name={place.name} onDelete={() => setDeleting(place)}>
          {archives.get(place.id)?.map((visit) => (
            <a key={visit.id} href={"scene.html#" + encodeURIComponent(visit.id)}>
              {visit.name} <b>{date.format(new Date(visit.createdAt))}</b>
            </a>
          ))}
          {deletedItem}
        </PlaceMenu>
        {account}
      </TopBar>
      <h1 className="sr-only">Places</h1>
      <ul className="scene-cards" ref={list} onScroll={onScroll}>
        {places.map((scene, i) => (
          <Slide
            key={scene.id}
            scene={scene}
            colour={colour(scene.id)}
            current={i === index}
            live={active.includes(scene.id)}
            simulated={simulated.has(scene.id)}
            fallback={image(scene)}
            intent={intent}
          />
        ))}
      </ul>
      <div className="dock" role="group" aria-label="All places">
        <div>
          {places.map((scene, i) => (
            <Stop
              key={scene.id}
              scene={scene}
              colour={colour(scene.id)}
              current={i === index}
              live={active.includes(scene.id)}
              fallback={image(scene)}
              onClick={() => go(i)}
            />
          ))}
        </div>
        {!scoped && <NewPlace />}
      </div>
      {extras}
    </>
  );
}
