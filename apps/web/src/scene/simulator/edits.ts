import type { Offset } from "./pose";

export interface Edit {
  id: string;
  offset?: Offset;
  hidden?: boolean;
}
type Read = <T>(path: string, body?: object) => Promise<T>;
interface Status {
  versions?: { version: number }[] | null;
}

/**
 * Saves Simulator edits as new model versions, one request at a time. Edits made while a save
 * is in flight are merged per object and sent next, so a fast drag costs at most two requests.
 * A stale base (someone else, or the agent, committed first) re-reads the latest version once.
 */
export function editor(read: Read, onSaved: () => void, onFailed: () => void) {
  let pending = new Map<string, Edit>();
  let flight: Promise<void> | null = null;
  let base: number | null = null;
  async function latest() {
    const status = await read<Status>("/agent");
    const version = status.versions?.at(-1)?.version;
    if (version == null) throw Error("No model to edit");
    return version;
  }
  async function send(edits: Edit[]) {
    base ??= await latest();
    for (let attempt = 0; ; attempt++) {
      try {
        const next = await read<{ version: number }>(
          "/agent/versions/" + String(base) + "/edits",
          { edits },
        );
        base = next.version;
        return;
      } catch (error) {
        if (attempt) throw error;
        base = await latest();
      }
    }
  }
  async function drain() {
    while (pending.size) {
      const batch = Array.from(pending.values());
      pending = new Map();
      try {
        await send(batch);
        onSaved();
      } catch {
        onFailed();
      }
    }
    flight = null;
  }
  return {
    push(edit: Edit) {
      const merged = { ...pending.get(edit.id), ...edit };
      pending.set(edit.id, merged);
      flight ??= drain();
      return flight;
    },
    /** Undo: a new version that copies the one before the latest. */
    async undo() {
      await flight;
      const status = await read<Status>("/agent");
      const versions = status.versions ?? [];
      const previous = versions.at(-2)?.version;
      if (previous == null) return false;
      await read("/agent/rollback/" + String(previous), {});
      base = null;
      onSaved();
      return true;
    },
    get busy() {
      return !!flight;
    },
  };
}
