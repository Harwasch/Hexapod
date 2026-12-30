import { useEffect, useState } from "react";
import { ArrowRight, ClipboardPaste, Copy, Monitor, Video } from "lucide-react";
import type { components } from "@twin/contracts";
import { sceneBase, sceneHeaders } from "./api";

export function Tapo({ id, paired }: { id: string; paired: boolean }) {
  const [pair, setPair] = useState<components["schemas"]["Pairing"]>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [conflict, setConflict] = useState(false);
  const revoke = paired || conflict;
  useEffect(() => {
    if (!pair) return;
    const timer = setTimeout(() => setPair(undefined), pair.seconds * 1000);
    return () => clearTimeout(timer);
  }, [pair]);
  async function change() {
    setBusy(true);
    setMessage("");
    setPair(undefined);
    try {
      const result = await fetch(sceneBase(id) + "/tapo", {
        method: revoke ? "DELETE" : "POST",
        cache: "no-store",
        headers: sceneHeaders(),
      });
      if (result.status === 409) {
        setConflict(true);
        return;
      }
      if (!result.ok) throw Error();
      setConflict(false);
      if (!revoke) setPair((await result.json()) as components["schemas"]["Pairing"]);
    } catch {
      setMessage("Unavailable");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="tapo">
      <button disabled={busy} onClick={() => void change()}>
        <Video />
        {revoke ? "Revoke Tapo" : "Pair Tapo"}
      </button>
      {pair && !revoke && (
        <>
          <input
            readOnly
            aria-label="Pairing code"
            value={pair.code}
            onFocus={(e) => e.currentTarget.select()}
          />
          <button
            onClick={() =>
              void navigator.clipboard.writeText(pair.code).then(
                () => setMessage("Copied"),
                () => setMessage("Select code"),
              )
            }
          >
            <Copy />
            Copy
          </button>
          <small>
            {pair.seconds % 60 === 0
              ? String(pair.seconds / 60) + " min"
              : String(pair.seconds) + " s"}
          </small>
          <div className="bridge-step">
            <Monitor />
            WorldOps Bridge <ArrowRight /> <ClipboardPaste />
            Paste code
          </div>
        </>
      )}
      {message && <span role="status">{message}</span>}
    </div>
  );
}
