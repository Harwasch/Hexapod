/** How long a revision may arrive after a later one before the whole place is read again. */
export const LATE_MS = 600;

/**
 * Apply revisions in order. The live builder and the server announce them separately, so
 * neighbours can swap on the way. One that is early waits briefly for the missing one;
 * only a revision that never comes costs a full read.
 */
export function inOrder<D extends { version: number }>(
  apply: (delta: D) => boolean,
  version: () => number,
  reload: () => void,
) {
  const early = new Map<number, D>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  function give() {
    clearTimeout(timer);
    timer = undefined;
    early.clear();
    reload();
  }
  return {
    receive(delta: D) {
      if (delta.version > version() + 1) {
        early.set(delta.version, delta);
        timer ??= setTimeout(give, LATE_MS);
        return;
      }
      if (!apply(delta)) {
        give();
        return;
      }
      for (let next; (next = early.get(version() + 1));) {
        early.delete(next.version);
        if (!apply(next)) {
          give();
          return;
        }
      }
      for (const known of early.keys()) if (known <= version()) early.delete(known);
      clearTimeout(timer);
      timer = early.size ? setTimeout(give, LATE_MS) : undefined;
    },
    dispose() {
      clearTimeout(timer);
      early.clear();
    },
  };
}
