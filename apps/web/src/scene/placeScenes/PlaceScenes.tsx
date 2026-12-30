import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { Box, Check, Move, RotateCw, TriangleAlert, Undo2 } from "lucide-react";
import type { join } from "../room";
import { placeOverlay, type Handles, type PlaceOverlay } from "./overlay";
import { placeScene, readScenes, undoPlacement } from "./api";
import { dragged, movesOf, poseBody, turned, type Ground, type PlaceScene } from "./pose";
import { placedSince } from "./events";
import { clock, day } from "../timeline/times";
import "./placeScenes.css";

type Session = ReturnType<typeof join>;
const STEP_M = 0.1;
const STEP_RAD = (5 * Math.PI) / 180;

/**
 * The place's other scenes. One that is not lined up yet is only ever drawn by itself, one
 * tap from the rest; its "Line up" lays it over the place, faint and in its ring, to be
 * placed by hand (drag, turn, Done, Undo). The server's own moves slide.
 */
export function PlaceScenes({
  session,
  place,
  active = true,
  at,
}: {
  active?: boolean;
  session: Session;
  place: string;
  /** The instant on the timeline, or null at now. */
  at: number | null;
}) {
  const { state } = session;
  const shown = useSyncExternalStore(state.store.subscribe, () => state.scenes(at ?? Infinity));
  const overlay = useRef<PlaceOverlay | null>(null);
  const [scenes, setScenes] = useState<PlaceScene[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [target, setTarget] = useState<Ground | null>(null);
  const [batch, setBatch] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const handled = useRef(new Set<string>());
  const center = useRef<HTMLButtonElement>(null);
  const yaw = useRef<HTMLButtonElement>(null);
  const drag = useRef<{
    kind: "move" | "turn";
    start: Ground;
    from: { x: number; z: number };
  } | null>(null);

  const refresh = useCallback(() => {
    void readScenes(place)
      .then((data) => {
        // An older API has no scene listing: draw nothing extra.
        const list = Array.isArray(data.scenes) ? data.scenes : [];
        setScenes(list);
      })
      .catch(() => undefined);
  }, [place]);

  useEffect(() => {
    const { layer, remove } = session.view.attach(placeOverlay);
    overlay.current = layer;
    const stop = layer.watch((h: Handles | null) => {
      for (const [ref, at] of [
        [center, h?.center],
        [yaw, h?.yaw],
      ] as const) {
        const node = ref.current;
        if (!node) continue;
        node.hidden = !at;
        if (at) node.style.transform = `translate(${String(at.x)}px, ${String(at.y)}px)`;
      }
    });
    refresh();
    const store = session.state.store;
    const seen = new Set(store.getState().events.map((e) => e.id));
    const unsubscribe = store.subscribe((state) => {
      const placed = placedSince(state.events, seen);
      let changed = false;
      for (const event of placed) {
        const id = (event.payload as { batch?: unknown }).batch;
        if (typeof id === "string" && handled.current.has(id)) continue;
        layer.slide(movesOf(event.payload));
        changed = true;
      }
      if (changed) refresh();
    });
    return () => {
      unsubscribe();
      stop();
      remove();
      overlay.current = null;
    };
  }, [session, refresh]);

  const visible = !!shown.choices.length || (active && at === null);
  if (!visible && selected) {
    setTarget(null);
    setFailed(false);
    setSelected(null);
  }
  // Revert a hand preview on dismissal without interrupting a confirmed slide.
  const preview = useRef<string | null>(null);
  const editing = target ? selected : null;
  useEffect(() => {
    const layer = overlay.current;
    layer?.select(selected);
    if (!visible) {
      drag.current = null;
      if (preview.current) layer?.preview(preview.current, null);
    }
    preview.current = editing;
  }, [selected, scenes, visible, editing]);

  const loose = new Set(shown.choices.filter((c) => !c.aligned).map((c) => c.key));
  const apart = loose.has(shown.current ?? "");
  // A scene that joined the place stays where it is, and can still be moved by hand.
  const others = apart ? [] : scenes.filter((s) => !s.main && !loose.has(s.sceneGroup));
  const lining = selected !== null && selected === shown.current;
  // Rings and faintness belong to what is laid over the place, not to a scene by itself.
  useEffect(() => {
    overlay.current?.scenes(
      scenes.filter((s) =>
        loose.has(s.sceneGroup) ? s.sceneGroup === selected : !apart || lining,
      ),
    );
  });
  const look = (key: string) => {
    if (selected && target) overlay.current?.preview(selected, null);
    setTarget(null);
    setFailed(false);
    setSelected(null);
    state.choose(key);
  };
  /** Lay the scene on screen over the place, or take it off again. */
  const lineUp = () => {
    if (!shown.current) return;
    if (lining) return look(shown.current);
    state.choose(shown.current, true);
    setSelected(shown.current);
  };
  const choose = (group: string) => {
    if (selected && target) overlay.current?.preview(selected, null);
    setTarget(null);
    setFailed(false);
    setSelected(selected === group ? null : group);
  };
  const show = (next: Ground) => {
    if (!selected) return;
    setTarget(next);
    overlay.current?.preview(selected, next);
  };
  const kindOf = (node: HTMLElement) => (node.dataset.kind === "turn" ? "turn" : "move");
  const begin = (event: PointerEvent<HTMLButtonElement>) => {
    const kind = kindOf(event.currentTarget);
    const start = target ?? (selected && overlay.current?.ground(selected));
    const from = overlay.current?.hit(event.clientX, event.clientY);
    if (!start || !from) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { kind, start, from };
  };
  const follow = (event: PointerEvent<HTMLButtonElement>) => {
    const d = drag.current;
    const to = d && overlay.current?.hit(event.clientX, event.clientY);
    if (!d || !to) return;
    show(d.kind === "move" ? dragged(d.start, d.from, to) : turned(d.start, d.from, to));
  };
  const end = (event: PointerEvent<HTMLButtonElement>) => {
    drag.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId);
  };
  const nudge = (event: KeyboardEvent<HTMLButtonElement>) => {
    const kind = kindOf(event.currentTarget);
    const start = target ?? (selected && overlay.current?.ground(selected));
    if (!start) return;
    const keys: Record<string, [number, number]> = {
      ArrowLeft: [-1, 0],
      ArrowRight: [1, 0],
      ArrowUp: [0, -1],
      ArrowDown: [0, 1],
    };
    const step = keys[event.key];
    if (!step) return;
    event.preventDefault();
    if (kind === "move")
      show({ ...start, x: start.x + step[0] * STEP_M, z: start.z + step[1] * STEP_M });
    else show({ ...start, yaw: start.yaw + (step[0] || -step[1]) * STEP_RAD });
  };
  async function act(run: () => Promise<{ batch: string; moves: unknown[] }>, done: boolean) {
    setBusy(true);
    setFailed(false);
    try {
      const reply = await run();
      handled.current.add(reply.batch);
      overlay.current?.slide(movesOf(reply), true);
      setBatch(done ? reply.batch : null);
      setTarget(null);
      refresh();
    } catch {
      if (done && selected) overlay.current?.preview(selected, null);
      setTarget(null);
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  const history = at !== null;
  if (!shown.choices.length && (history || (!others.length && !batch))) return null;
  if (!active && !shown.choices.length) return <span hidden className="scenes-available" />;
  return (
    <>
      <div className="place-scenes" role="toolbar" aria-label="Scenes">
        {shown.choices.length > 1 && (
          <div className="place-choices" role="group" aria-label="Scans">
            {shown.choices.map((c) => (
              <button
                key={c.key}
                aria-pressed={c.key === shown.current}
                onClick={() => look(c.key)}
              >
                {day(c.newest)}, {clock(c.newest)}
              </button>
            ))}
          </div>
        )}
        {apart && !history && (
          <button aria-label="Line up" title="Line up" aria-pressed={lining} onClick={lineUp}>
            <Move aria-hidden />
          </button>
        )}
        {!history &&
          others.map((s, i) => (
            <button
              key={s.sceneGroup}
              aria-label={"Scene " + String(i + 2)}
              aria-pressed={selected === s.sceneGroup}
              data-placement={s.placement}
              onClick={() => choose(s.sceneGroup)}
            >
              <Box aria-hidden />
            </button>
          ))}
        {!history && selected && target && (
          <button
            aria-label="Done"
            className="place-done"
            disabled={busy}
            onClick={() => void act(() => placeScene(place, selected, poseBody(target)), true)}
          >
            <Check aria-hidden />
          </button>
        )}
        {!history && batch && !target && (
          <button
            aria-label="Undo"
            disabled={busy}
            onClick={() => void act(() => undoPlacement(place, batch), false)}
          >
            <Undo2 aria-hidden />
          </button>
        )}
        {failed && (
          <span role="alert" aria-label="Not placed" className="place-failed">
            <TriangleAlert aria-hidden />
          </span>
        )}
      </div>
      <div className="place-handles">
        {!history && selected && (
          <>
            <button
              ref={center}
              hidden
              aria-label="Move scene"
              className="place-handle"
              data-kind="move"
              onPointerDown={begin}
              onPointerMove={follow}
              onPointerUp={end}
              onPointerCancel={end}
              onKeyDown={nudge}
            >
              <Move aria-hidden />
            </button>
            <button
              ref={yaw}
              hidden
              aria-label="Turn scene"
              className="place-handle place-yaw"
              data-kind="turn"
              data-yaw-deg={target ? Math.round((target.yaw * 180) / Math.PI) : undefined}
              onPointerDown={begin}
              onPointerMove={follow}
              onPointerUp={end}
              onPointerCancel={end}
              onKeyDown={nudge}
            >
              <RotateCw aria-hidden />
            </button>
          </>
        )}
      </div>
    </>
  );
}
