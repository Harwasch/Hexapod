import { Bell, BellOff, Trash2 } from "lucide-react";
import { useState } from "react";
import { askToNotify, tidy, type Alerts } from "./alerts";
import type { Mark } from "./marks";
import { clock } from "./times";

/** Alerts in the owner's own words: write one, reword it, silence it or hide its marks. */
export function AlertRows({
  alerts,
  marks,
  hidden,
  show,
}: {
  alerts: Alerts;
  marks: Mark[];
  hidden: ReadonlySet<string>;
  show: (id: string, on: boolean) => void;
}) {
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(action: Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action;
      return true;
    } catch {
      setError("Not saved. Try again.");
      return false;
    } finally {
      setBusy(false);
    }
  }
  function done() {
    setText("");
    setEditing(undefined);
  }
  const words = tidy(text);
  return (
    <>
      {(alerts.available || editing) && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (words.length < 2) return;
            askToNotify();
            void run(alerts.save(words, editing)).then((ok) => ok && done());
          }}
        >
          <input
            aria-label="Tell me every time"
            placeholder="Tell me every time…"
            autoComplete="off"
            maxLength={120}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <button disabled={busy || words.length < 2}>{editing ? "Save" : "Add"}</button>
          {editing && (
            <button
              type="button"
              className="remove"
              aria-label="Remove alert"
              disabled={busy}
              onClick={() => void run(alerts.remove(editing)).then((ok) => ok && done())}
            >
              <Trash2 />
            </button>
          )}
        </form>
      )}
      {alerts.pausedUntil !== null && alerts.list.length > 0 && (
        <p>Alerts paused until {clock(alerts.pausedUntil)}</p>
      )}
      {error && <p role="alert">{error}</p>}
      {alerts.list.map((a) => {
        const row = "alert:" + a.id;
        const on = !hidden.has(row);
        return (
          <div className="alert-row" key={a.id}>
            <button
              className="name"
              aria-label={"Edit " + a.text}
              aria-pressed={editing === a.id}
              onClick={() => {
                if (editing === a.id) return done();
                setEditing(a.id);
                setText(a.text);
              }}
            >
              <b title={a.text}>{a.text}</b>
              <em>{marks.filter((m) => m.alert === a.id).length}</em>
            </button>
            <button
              className="bell"
              aria-label={"Notify me: " + a.text}
              title="Notify me"
              aria-pressed={a.notify}
              disabled={busy}
              onClick={() => {
                if (!a.notify) askToNotify();
                void run(alerts.notify(a.id, !a.notify));
              }}
            >
              {a.notify ? <Bell /> : <BellOff />}
            </button>
            <button
              className="toggle"
              role="switch"
              aria-checked={on}
              aria-label={a.text}
              onClick={() => show(row, !on)}
            >
              <span />
            </button>
          </div>
        );
      })}
      {(alerts.available || alerts.list.length > 0) && <hr />}
    </>
  );
}
