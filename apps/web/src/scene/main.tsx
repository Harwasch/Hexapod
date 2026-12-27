import { useCallback, lazy, Suspense, useEffect, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ArrowLeft } from "lucide-react";
import { useSettings } from "@/state/settings";
import { ageNeeded, customerToken, linkOffered, restore, resumeBridge } from "./account";
import { AccountMenu } from "./AccountMenu";
import { failure, type Failure } from "./api";
import { loadRoomView, openSnapshot, prefetchLod, warmSplats } from "./prefetch";
import { BridgeApproval } from "./BridgeApproval";
import { SignIn } from "./SignIn";
import { TopBar } from "./TopBar";
import { colourOf, paint } from "./colours";
import { remembered } from "./remembered";
import { SceneIndex } from "./SceneIndex";
import { Busy } from "./Status";
import { No3D, ViewBoundary } from "./has3d";
import { has3D } from "./webgl";
import type { Snapshot } from "./store";
import "./scene.css";
import "./index.css";

import { startErrorReporting } from "@/lib/errorReport";

resumeBridge();
startErrorReporting();

const RoomView = lazy(loadRoomView);

/** The saved session couldn't be checked, so whether this person is signed in is unknown. */
let unreachable = false;
async function restoreSession() {
  unreachable = false;
  await restore().catch(() => (unreachable = true));
}

function subscribe(change: () => void) {
  window.addEventListener("hashchange", change);
  return () => window.removeEventListener("hashchange", change);
}

function Route({ id, retry, requestId }: { id: string; retry: () => void; requestId: string }) {
  const [error, setError] = useState<Failure | null>(() =>
    // Back from Google with a question still open, or no credential at all.
    ageNeeded() || linkOffered()
      ? "token"
      : import.meta.env.PROD && !useSettings.getState().writeToken.trim() && !customerToken()
        ? unreachable
          ? "offline"
          : "token"
        : null,
  );
  const requireOperator = useCallback(() => setError("token"), []);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  useEffect(() => {
    if (!id || error) return;
    const controller = new AbortController();
    const { signal } = controller;
    // The view's code and the snapshot load side by side, not one after the other.
    void loadRoomView().catch(() => undefined);
    void openSnapshot(id, signal)
      .then((data) => {
        if (signal.aborted) return;
        // The place exists: its manifest next, before the view mounts (a hover read both).
        prefetchLod(id);
        warmSplats(data);
        setSnapshot(data);
      })
      .catch((reason: unknown) => {
        if (!signal.aborted) setError(failure(reason));
      });
    return () => controller.abort();
  }, [id, error]);

  // An open place keeps the colour it has on the list, and Back returns to it.
  const listed = !id && !error && !requestId;
  useEffect(() => {
    if (id) remembered.current = id;
    if (!listed) paint(id ? colourOf(id) : undefined);
  }, [id, listed]);

  const [gl] = useState(() => !id || has3D());
  if (id && !gl)
    return (
      <div className="scene-browser">
        <TopBar />
        <No3D />
      </div>
    );
  if (snapshot && !error)
    return (
      <ViewBoundary>
        <Suspense fallback={<Busy label="Connecting" />}>
          <RoomView initial={snapshot} onFailure={setError} />
        </Suspense>
      </ViewBoundary>
    );

  if (listed)
    return (
      <div className="scene-browser">
        <SceneIndex
          onFailure={setError}
          account={<AccountMenu signIn={() => setError("token")} changed={retry} />}
        />
      </div>
    );
  return (
    <div className="scene-browser">
      <TopBar>
        {!id && error !== "token" && (
          <AccountMenu signIn={() => setError("token")} changed={retry} />
        )}
      </TopBar>
      {error === "token" ? (
        <SignIn retry={retry} ownerOnly={!!requestId} />
      ) : error === "missing" ? (
        <div className="scene-prompt">
          <h1>Place not found</h1>
          <a href="scene.html">
            <ArrowLeft />
            Places
          </a>
        </div>
      ) : error === "offline" ? (
        <div className="scene-prompt">
          <h1>Offline</h1>
          <button
            onClick={() => {
              if (unreachable) void restoreSession().then(retry);
              else retry();
            }}
          >
            Reconnect
          </button>
        </div>
      ) : requestId ? (
        <BridgeApproval requestId={requestId} signIn={requireOperator} />
      ) : (
        <Busy label="Connecting" />
      )}
    </div>
  );
}

export function App() {
  const hash = useSyncExternalStore(subscribe, () => location.hash.slice(1));
  const [attempt, setAttempt] = useState(0);
  const requestId = /^bridge\/([A-Za-z0-9_-]{43})$/.exec(hash)?.[1] ?? "";
  return (
    <Route
      requestId={requestId}
      key={hash + ":" + String(attempt)}
      id={requestId ? "" : hash}
      retry={() => setAttempt(attempt + 1)}
    />
  );
}

const root = document.getElementById("root");
// A session from an earlier visit first, so a signed-in customer never sees Sign in.
if (root) void restoreSession().then(() => createRoot(root).render(<App />));
