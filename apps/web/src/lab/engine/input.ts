/**
 * Listens (never prevents) for every way a visitor scrolls: wheel and trackpad, touch, keys,
 * and plain scroll events for the rest (scrollbar drags, find-in-page, autoscroll). Each event
 * goes through the MotionGate; a counted one drives the pacer that way.
 */
import { MotionGate, type Direction, type Source } from "./pacer";

const KEYS: Record<string, Direction> = {
  ArrowDown: 1,
  PageDown: 1,
  End: 1,
  " ": 1,
  ArrowUp: -1,
  PageUp: -1,
  Home: -1,
};

/** `drive` gets every counted direction; returns a function that stops listening. */
export function listen(drive: (dir: Direction) => void): () => void {
  const gate = new MotionGate();
  const feed = (source: Source, delta: number) => {
    const dir = gate.feed(source, delta, performance.now());
    if (dir) drive(dir);
  };
  const onWheel = (event: WheelEvent) => {
    // Lines and pages to pixels (Firefox reports lines): only the sign and the ratio within a
    // gesture matter to the gate, so a rough scale is enough.
    const scale = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? innerHeight : 1;
    feed("wheel", event.deltaY * scale);
  };
  let touchY: number | null = null;
  const onTouchStart = (event: TouchEvent) => {
    gate.touch(true);
    touchY = event.touches[0]?.clientY ?? null;
  };
  const onTouchMove = (event: TouchEvent) => {
    const y = event.touches[0]?.clientY;
    if (y === undefined || touchY === null) return;
    // A finger moving up scrolls toward the end of the page.
    feed("touch", touchY - y);
    touchY = y;
  };
  const onTouchEnd = (event: TouchEvent) => {
    if (event.touches.length === 0) {
      gate.touch(false);
      touchY = null;
    }
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    const target = event.target;
    if (target instanceof HTMLElement && target.closest("input, select, textarea, button")) return;
    const dir = KEYS[event.key];
    if (dir) feed("key", event.shiftKey && event.key === " " ? -dir : dir);
  };
  let lastY = window.scrollY;
  const onScroll = () => {
    const y = window.scrollY;
    feed("scroll", y - lastY);
    lastY = y;
  };
  const passive = { passive: true } as const;
  addEventListener("wheel", onWheel, passive);
  addEventListener("touchstart", onTouchStart, passive);
  addEventListener("touchmove", onTouchMove, passive);
  addEventListener("touchend", onTouchEnd, passive);
  addEventListener("touchcancel", onTouchEnd, passive);
  addEventListener("keydown", onKey, passive);
  addEventListener("scroll", onScroll, passive);
  return () => {
    removeEventListener("wheel", onWheel);
    removeEventListener("touchstart", onTouchStart);
    removeEventListener("touchmove", onTouchMove);
    removeEventListener("touchend", onTouchEnd);
    removeEventListener("touchcancel", onTouchEnd);
    removeEventListener("keydown", onKey);
    removeEventListener("scroll", onScroll);
  };
}
