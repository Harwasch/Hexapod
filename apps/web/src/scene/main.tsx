import { useCallback, lazy, Suspense, useEffect, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ArrowLeft, ScanLine, WifiOff } from "lucide-react";
import type { ReactNode } from "react";
import { useSettings } from "@/state/settings";
import { ageNeeded, customerToken, linkOffered, restore, resumeBridge } from "./account";
import { AccountFrame } from "./AccountFrame";
import { AccountMenu } from "./AccountMenu";
import { accountHeaders, failure, setPlaceKey, type Failure } from "./api";
import { forgetGuest, guestOf } from "./guest";
import { loadRoomView, openSnapshot, prefetchLod, warmSplats } from "./prefetch";
import { BridgeApproval } from "./BridgeApproval";
import { SignIn } from "./SignIn";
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

function PlacesHeader({ children, place }: { children?: ReactNode; place: string }) {
  return (
    <header className="product-bar" data-testid="product-bar">
      <a href="scene.html">
        <svg viewBox="0 0 26 26" aria-hidden="true">
          <path
            d="M13 2 23 7.5v11L13 24 3 18.5v-11z"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinejoin="round"
          />
          <path d="M13 13 23 7.5v11L13 24z" fill="currentColor" />
        </svg>
        Teloverse
      </a>
      <AccountFrame
        place={place.length ? place : (history.state as { place?: string } | null)?.place}
      >
        {children}
      </AccountFrame>
    </header>
  );
}

const RoomView = lazy(loadRoomView);
const GuestView = lazy(() => import("./GuestView"));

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
  // A visitor's own scan, kept by this browser. Its key speaks until it is saved.
  const [guest] = useState(() => {
    const kept = id ? guestOf(id) : null;
    setPlaceKey(kept?.key ?? "");
    return kept;
  });
  const [error, setError] = useState<Failure | null>(() =>
    // Back from Google with a question still open, or no credential at all.
    ageNeeded() || linkOffered()
      ? "token"
      : import.meta.env.PROD &&
          !guest &&
          !useSettings.getState().writeToken.trim() &&
          !customerToken()
        ? unreachable
          ? "offline"
          : "token"
        : null,
  );
  /** A key that stopped working: the scan was saved from the other screen, or its day is over.
   * Whoever saved it signs in and sees it as their own. */
  const lost = useCallback(
    (reason: Failure) => {
      if (guest && reason === "token") {
        forgetGuest();
        setPlaceKey("");
        if ("Authorization" in accountHeaders()) return retry();
      }
      setError(reason);
    },
    [guest, retry],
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
        prefetchLod(id, signal);
        warmSplats(data);
        setSnapshot(data);
      })
      .catch((reason: unknown) => {
        if (!signal.aborted) lost(failure(reason));
      });
    return () => controller.abort();
  }, [id, error, lost]);

  const [gl] = useState(() => !id || has3D());
  if (id && !gl)
    return (
      <div className="scene-browser">
        <PlacesHeader place={id} />
        <No3D />
      </div>
    );
  if (snapshot && !error)
    return (
      <ViewBoundary>
        <Suspense fallback={<Busy label="Connecting" />}>
          {guest ? (
            <GuestView initial={snapshot} guest={guest} onFailure={lost} />
          ) : (
            <RoomView initial={snapshot} onFailure={setError} />
          )}
        </Suspense>
      </ViewBoundary>
    );

  return (
    <div className="scene-browser">
      <PlacesHeader place={id}>
        {!id && error !== "token" && (
          <AccountMenu signIn={() => setError("token")} changed={retry} />
        )}
      </PlacesHeader>
      {error === "token" ? (
        <SignIn retry={retry} ownerOnly={!!requestId} />
      ) : error === "missing" ? (
        <div className="scene-prompt">
          <h1>
            <ScanLine />
            Place not found
          </h1>
          <a href="scene.html">
            <ArrowLeft />
            Places
          </a>
        </div>
      ) : error === "offline" ? (
        <div className="scene-prompt">
          <h1>
            <WifiOff />
            Offline
          </h1>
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
      ) : id ? (
        <Busy label="Connecting" />
      ) : (
        <SceneIndex onFailure={setError} />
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
if (root)
  void restoreSession().then(() => {
    const app = createRoot(root);
    app.render(<App />);
    // The browser may keep this page for Back, with its 3D model, while the camera page opens:
    // together more than a phone has. Let go of it, and build it anew on return.
    window.addEventListener("pagehide", () => app.unmount());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) location.reload();
    });
  });
