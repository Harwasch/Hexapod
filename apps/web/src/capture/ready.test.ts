import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Readiness, SILENT_MS, WAIT_MS, WARM_MS } from "./ready";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

function waiting(r: Readiness) {
  const stop = new AbortController();
  const state = { done: false, stop };
  void r.wait(stop.signal).then(() => (state.done = true));
  return state;
}

it("holds a press until the server is up", async () => {
  const r = new Readiness();
  r.want();
  const press = waiting(r);
  r.answer(false);
  await vi.advanceTimersByTimeAsync(20_000);
  expect(press.done).toBe(false);
  r.answer(true);
  await vi.advanceTimersByTimeAsync(0);
  expect(press.done).toBe(true);
});

it("does not wait for a server that is silent, refuses or takes too long", async () => {
  const silent = new Readiness();
  silent.want();
  const a = waiting(silent);
  await vi.advanceTimersByTimeAsync(SILENT_MS + 1);
  expect(a.done).toBe(true);

  const slow = new Readiness();
  slow.want();
  const b = waiting(slow);
  slow.answer(false);
  await vi.advanceTimersByTimeAsync(WAIT_MS - 10);
  expect(b.done).toBe(false);
  await vi.advanceTimersByTimeAsync(20);
  expect(b.done).toBe(true);

  const refused = new Readiness();
  refused.want();
  const c = waiting(refused);
  refused.answer(false);
  await vi.advanceTimersByTimeAsync(SILENT_MS + 1);
  refused.answer(null);
  await vi.advanceTimersByTimeAsync(0);
  expect(c.done).toBe(true);
});

it("lets a press be called off, and a device with its own position start at once", async () => {
  const r = new Readiness();
  r.want();
  const press = waiting(r);
  press.stop.abort();
  await vi.advanceTimersByTimeAsync(0);
  expect(press.done).toBe(true);
  const own = waiting(new Readiness());
  await vi.advanceTimersByTimeAsync(0);
  expect(own.done).toBe(true);
});

it("stops asking for an open page nobody scans with, and doubts an old yes", async () => {
  const r = new Readiness();
  r.want();
  r.answer(true);
  expect(r.asking(false)).toBe(true);
  await vi.advanceTimersByTimeAsync(WARM_MS + 1);
  expect(r.asking(false)).toBe(false);
  expect(r.asking(true)).toBe(true);
  r.want();
  const press = waiting(r);
  r.answer(false);
  await vi.advanceTimersByTimeAsync(1000);
  expect(press.done).toBe(false);
});
