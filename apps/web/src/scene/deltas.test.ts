import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { inOrder, LATE_MS } from "./deltas";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function fixture() {
  const seen: number[] = [];
  let version = 0;
  const reload = vi.fn();
  const list = inOrder<{ version: number; bad?: boolean }>(
    (d) => {
      if (d.bad) return false;
      if (d.version <= version) return true;
      version = d.version;
      seen.push(version);
      return true;
    },
    () => version,
    reload,
  );
  return { seen, reload, list };
}

test("swapped neighbours apply in order without reading the place again", () => {
  const { seen, reload, list } = fixture();
  for (const version of [1, 3, 4, 2, 5]) list.receive({ version });
  vi.advanceTimersByTime(LATE_MS * 2);
  expect(seen).toEqual([1, 2, 3, 4, 5]);
  expect(reload).not.toHaveBeenCalled();
});

test("a revision that never comes reads the place once", () => {
  const { seen, reload, list } = fixture();
  for (const version of [1, 3, 4]) list.receive({ version });
  expect(reload).not.toHaveBeenCalled();
  vi.advanceTimersByTime(LATE_MS * 2);
  expect(seen).toEqual([1]);
  expect(reload).toHaveBeenCalledOnce();
});

test("a change that needs a read asks at once, and leaving cancels", () => {
  const { reload, list } = fixture();
  list.receive({ version: 1, bad: true });
  expect(reload).toHaveBeenCalledOnce();
  list.receive({ version: 9 });
  list.dispose();
  vi.advanceTimersByTime(LATE_MS * 2);
  expect(reload).toHaveBeenCalledOnce();
});
