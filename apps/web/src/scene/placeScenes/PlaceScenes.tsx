import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { Box, Check, Move, RotateCw, TriangleAlert, Undo2 } from "lucide-react";
import type { join } from "../room";
import { placeOverlay, type Handles, type PlaceOverlay } from "./overlay";
import { placeScene, readScenes, undoPlacement } from "./api";
import { dragged, movesOf, poseBody, turned, type Ground, type PlaceScene } from "./pose";
import { placedSince } from "./events";
import "./placeScenes.css";

type Session = ReturnType<typeof join>;
const STEP_M = 0.1;
const STEP_RAD = (5 * Math.PI) / 180;

/**
 * The place's other scenes: each one's ring and faintness on the stage, a smooth slide
 * when the server places one, and a hand nudge (drag, turn, Done, Undo) for the operator.
 */
export function PlaceScenes({
  session,
  place,
  active = true,
}: {
  active?: boolean;
  session: Session;
  place: string;
}) {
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
        overlay.current?.scenes(list);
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

  useEffect(() => {
    overlay.current?.select(active ? selected : null);
  }, [selected, scenes, active]);

  const others = scenes.filter((s) => !s.main);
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

  if (!others.length && !batch) return null;
  if (!active) return <span hidden className="scenes-available" />;
  return (
    <>
      <div className="place-scenes" role="toolbar" aria-label="Scenes">
        {others.map((s, i) => (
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
        {selected && target && (
          <button
            aria-label="Done"
            className="place-done"
            disabled={busy}
            onClick={() => void act(() => placeScene(place, selected, poseBody(target)), true)}
          >
            <Check aria-hidden />
          </button>
        )}
        {batch && !target && (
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
        {selected && (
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
