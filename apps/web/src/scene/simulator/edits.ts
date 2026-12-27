import type { components } from "@twin/contracts";
import { modelPrefix } from "../store";
import { delta, same, valid, type Offset } from "./pose";

type Schemas = components["schemas"];
type Status = Pick<Schemas["AgentStatus"], "versions">;
type Version = Schemas["ModelVersion"];

/** One object as the person left it, and as the server's row had it. */
export interface Edit {
  id: string;
  offset: Offset | null;
  hidden: boolean;
  server: { version: number; offset: Offset | null; hidden: boolean };
}
type Read = <T>(path: string, body?: object) => Promise<T>;
/** The API takes at most this many objects per version. */
const MAX_EDITS = 64;

function latestOf(status: Status) {
  const version = status.versions?.at(-1);
  if (!version) throw Error("No model to edit");
  return version;
}

/** Follow restores back to the version whose content is showing. */
function shown(versions: Version[], version: Version): Version {
  const source = versions.find((v) => v.version === version.restored);
  return source && source.version < version.version ? shown(versions, source) : version;
}

/**
 * Saves the Simulator sandbox as one new model version, one request at a time. The API moves
 * an object by a delta on top of its current offset, so a request is only ever repeated when
 * the server says 409 (nothing was written): any other failure may have been applied.
 */
export function editor(read: Read) {
  let queue: Promise<unknown> = Promise.resolve();
  // What the last save left on the server, until the object's own row catches up.
  const written = new Map<string, Edit>();

  function serial<T>(work: () => Promise<T>) {
    const next = queue.then(work);
    queue = next.catch(() => undefined);
    return next;
  }
  function wire(edit: Edit): Schemas["ObjectEdit"] | undefined {
    const last = written.get(edit.id);
    const now = last?.server.version === edit.server.version ? last : edit.server;
    const move = !same(edit.offset, now.offset);
    const hide = edit.hidden !== now.hidden;
    if (!move && !hide) return undefined;
    return {
      id: edit.id.slice(modelPrefix.length),
      ...(move ? { pose: delta(now.offset, edit.offset) } : {}),
      ...(hide ? { hidden: edit.hidden } : {}),
    };
  }
  async function send(edits: Schemas["ObjectEdit"][]) {
    for (let attempt = 0; ; attempt++) {
      const base = latestOf(await read<Status>("/agent")).version;
      try {
        const body: Schemas["ModelEdits"] = { edits };
        await read("/agent/versions/" + String(base) + "/edits", body);
        return;
      } catch (error) {
        if (attempt || (error as { status?: number }).status !== 409) throw error;
      }
    }
  }
  return {
    save: (edits: Edit[]) =>
      serial(async () => {
        const changed = edits.flatMap((edit) => {
          const body = wire(edit);
          return body ? [{ edit, body }] : [];
        });
        for (let i = 0; i < changed.length; i += MAX_EDITS) {
          const batch = changed.slice(i, i + MAX_EDITS);
          await send(batch.map((c) => c.body));
          for (const { edit } of batch) written.set(edit.id, edit);
        }
      }),
    /**
     * Step back over the person's own last saved edit, as a new version. The agent's builds are
     * not theirs to lose to a stray Ctrl+Z; the model menu restores those.
     */
    undo: () =>
      serial(async () => {
        const { versions = [] } = await read<Status>("/agent");
        const latest = versions.at(-1);
        if (!latest) return false;
        const showing = shown(versions, latest);
        const previous = versions.filter((v) => v.version < showing.version).at(-1);
        if (showing.provenance !== "edited" || !previous) return false;
        await read("/agent/rollback/" + String(previous.version), {});
        written.clear();
        return true;
      }),
  };
}

/** The server's offset on a row, if it is one. */
export function offsetOf(value: unknown): Offset | null {
  return valid(value) ? value : null;
}
