import { useEffect, useState } from "react";
import type { components } from "@twin/contracts";
import { apiBase, read, sceneBase, sceneHeaders, SceneError } from "./api";

interface Place {
  id: string;
  name: string;
  deletedAt?: string | null;
}
type Match = components["schemas"]["Match"];

async function post(url: string, body: object, signal?: AbortSignal) {
  const result = await fetch(url, {
    method: "POST",
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    cache: "no-store",
    body: JSON.stringify(body),
    signal,
  });
  if (!result.ok) throw new SceneError(result.status);
  return result;
}

export function BridgeApproval({ requestId, signIn }: { requestId: string; signIn: () => void }) {
  const [match, setMatch] = useState<Match>();
  const [checked, setChecked] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const age = (match?.ageSeconds ?? 0) + elapsed;
  const minutes = Math.floor(age / 60);
  const different = match?.differentNetwork === true;
  const [places, setPlaces] = useState<Place[]>([]);
  const [selected, select] = useState<Place>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const control = new AbortController();
    const { signal } = control;
    let timer: number | undefined;
    async function load() {
      const response = await post(apiBase + "/tapo/preview", { requestId }, signal);
      const device = (await response.json()) as Match;
      if (!Number.isInteger(device.ageSeconds) || typeof device.differentNetwork !== "boolean")
        throw new Error("Missing device checks");
      const started = Date.now();
      const rows = (await read<Place[]>(apiBase + "/scenes", signal)).filter(
        (row) => !row.deletedAt,
      );
      if (signal.aborted) return;
      const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - started) / 1000)));
      tick();
      timer = window.setInterval(tick, 1000);
      setPlaces(rows);
      setMatch(device);
      if (rows.length === 1) select(rows[0]);
      if (!rows.length) setMessage("No places");
    }
    void load().catch((error: unknown) => {
      if (signal.aborted) return;
      if (error instanceof SceneError && error.status === 401) signIn();
      else setMessage("Request unavailable");
    });
    return () => {
      control.abort();
      window.clearInterval(timer);
    };
  }, [requestId, signIn]);

  async function decide(place: Place, approve: boolean) {
    if (busy || (approve && different && !checked)) return;
    setBusy(true);
    try {
      await post(sceneBase(place.id) + "/tapo/device", {
        requestId,
        approve,
        wordMatches: approve,
        confirmDifferentNetwork: approve && different && checked,
      });
      setMessage(approve ? "Approved" : "Denied");
    } catch (error) {
      if (error instanceof SceneError && error.status === 401) signIn();
      else if (error instanceof SceneError && error.status === 428 && match) {
        setMatch({ ...match, differentNetwork: true });
        setBusy(false);
      } else
        setMessage(
          error instanceof SceneError && error.status === 409
            ? "Already paired"
            : "Request unavailable",
        );
    }
  }
  return (
    <section className="scene-prompt bridge-approval">
      {message ? (
        <>
          <h1 role="status">{message}</h1>
          <a href={message === "Approved" && selected ? "#" + selected.id : "scene.html"}>
            {message === "Approved" ? selected?.name : "Places"}
          </a>
        </>
      ) : !match ? (
        <span role="status">Connecting</span>
      ) : (
        <>
          <h1>
            {selected ? "Add this camera bridge to " + selected.name + "?" : "Choose a place"}
          </h1>
          <p>
            <bdi>{match.computer}</bdi> · <strong>{match.word}</strong>
            <small>
              Requested {minutes ? String(minutes) + " min " : ""}
              {age % 60} s ago
            </small>
          </p>
          {different && (
            <p role="alert">
              This bridge is on a different network. Adding it lets that PC publish camera feeds
              here. Deny any request you didn’t start.
            </p>
          )}
          {selected ? (
            <>
              <p>Compare the word in WorldOps Bridge on your PC. Ignore words sent in messages.</p>
              <label>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={busy}
                  onChange={(event) => {
                    setChecked(event.target.checked);
                    if (event.target.checked && !different) void decide(selected, true);
                  }}
                />
                {different ? "The word matches" : "The word matches. Add bridge"}
              </label>
              {different && checked && (
                <button disabled={busy} onClick={() => void decide(selected, true)}>
                  Confirm and add bridge
                </button>
              )}
              <button disabled={busy} onClick={() => void decide(selected, false)}>
                Deny
              </button>
            </>
          ) : (
            places.map((place) => (
              <button key={place.id} onClick={() => select(place)}>
                {place.name}
              </button>
            ))
          )}
        </>
      )}
    </section>
  );
}
