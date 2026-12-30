import { useEffect, useState } from "react";
import { ArrowRightLeft, MoreHorizontal, Trash2 } from "lucide-react";
import { Failed } from "../Status";
import { apiBase, read } from "../api";
import type { join } from "../room";
import type { Snapshot } from "../store";
import { usePopover } from "../usePopover";
import { day } from "./times";

type Scan = NonNullable<Snapshot["scans"]>[number];

/** Move or delete the scan under the handle. */
export function ScanOptions({
  inline = false,
  session,
  scan,
  place,
  onMoved,
  onDelete,
}: {
  inline?: boolean;
  session: ReturnType<typeof join>;
  scan: Scan;
  place: string;
  onMoved: () => void;
  onDelete: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const [moving, setMoving] = useState(false);
  const [choices, setChoices] = useState<Snapshot["scene"][]>([]);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const asking = (inline || open) && moving;
  useEffect(() => {
    if (!asking) return;
    const request = new AbortController();
    void read<Snapshot["scene"][]>(apiBase + "/scenes", request.signal)
      .then((rows) => {
        if (!request.signal.aborted) setChoices(rows.filter((row) => row.id !== place));
      })
      .catch(() => {
        if (!request.signal.aborted) fail("Offline");
      });
    return () => request.abort();
  }, [asking, place]);
  async function move(destination: string) {
    setBusy(true);
    fail("");
    try {
      await session.move(scan.id, destination);
      setOpen(false);
      setMoving(false);
      onMoved();
    } catch {
      fail("Move failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="scan-options" ref={ref}>
      {!inline && (
        <button
          aria-label="Scan options"
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
            setMoving(false);
            fail("");
          }}
        >
          <MoreHorizontal />
        </button>
      )}
      {(inline || open) && (
        <div className={inline ? "scan-actions" : "line-menu"}>
          {moving ? (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                const destination = new FormData(event.currentTarget).get("destination");
                if (typeof destination === "string" && destination) void move(destination);
              }}
            >
              <select aria-label="Destination" name="destination" required defaultValue="">
                <option value="" disabled>
                  Place
                </option>
                {choices.map((row) => (
                  <option value={row.id} key={row.id}>
                    {row.name} · {day(Date.parse(row.stoppedAt ?? row.updatedAt ?? row.createdAt))}{" "}
                    · {row.id.slice(0, 4)}
                  </option>
                ))}
              </select>
              <button className="primary" disabled={busy}>
                {busy ? "Moving…" : "Move"}
              </button>
              {inline && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setMoving(false);
                    fail("");
                  }}
                >
                  Cancel
                </button>
              )}
            </form>
          ) : (
            <>
              {scan.sensorId && (
                <button onClick={() => setMoving(true)}>
                  <ArrowRightLeft />
                  Move scan
                </button>
              )}
              <button
                className="delete-scan"
                onClick={() => {
                  setOpen(false);
                  onDelete();
                }}
              >
                <Trash2 />
                Delete scan
              </button>
            </>
          )}
          {error && <Failed>{error}</Failed>}
        </div>
      )}
    </div>
  );
}
