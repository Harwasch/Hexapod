import { lazy, Suspense, useEffect, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ArrowLeft, KeyRound, ScanLine, WifiOff } from "lucide-react";
import { ProductHeader } from "@/shared/ProductHeader";
import { useSettings } from "@/state/settings";
import { failure, read, sceneBase, type Failure } from "./api";
import { SceneIndex } from "./SceneIndex";
import type { Snapshot } from "./store";
import "./scene.css";
import "./index.css";

const RoomView = lazy(() => import("./RoomView"));

function subscribe(change: () => void) {
  window.addEventListener("hashchange", change);
  return () => window.removeEventListener("hashchange", change);
}

function TokenForm({ retry }: { retry: () => void }) {
  return (
    <form
      className="scene-prompt"
      onSubmit={(event) => {
        event.preventDefault();
        const token = new FormData(event.currentTarget).get("token");
        if (typeof token !== "string" || !token.trim()) return;
        useSettings.getState().set({ writeToken: token.trim() });
        retry();
      }}
    >
      <h1>
        <KeyRound />
        Write token
      </h1>
      <div>
        <input aria-label="Write token" type="password" name="token" autoComplete="off" required />
        <button>Connect</button>
      </div>
    </form>
  );
}

function Route({ id, retry }: { id: string; retry: () => void }) {
  const [error, setError] = useState<Failure | null>(() =>
    import.meta.env.PROD && !useSettings.getState().writeToken.trim() ? "token" : null,
  );
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  useEffect(() => {
    if (!id || error) return;
    const controller = new AbortController();
    const { signal } = controller;
    void read<Snapshot>(sceneBase(id) + "/snapshot", signal)
      .then((data) => {
        if (!signal.aborted) setSnapshot(data);
      })
      .catch((reason: unknown) => {
        if (!signal.aborted) setError(failure(reason));
      });
    return () => controller.abort();
  }, [id, error]);

  if (snapshot && !error)
    return (
      <Suspense fallback={<div className="scene-status">Connecting…</div>}>
        <RoomView initial={snapshot} onFailure={setError} />
      </Suspense>
    );

  return (
    <div className="scene-browser">
      <ProductHeader />
      {error === "token" ? (
        <TokenForm retry={retry} />
      ) : error === "missing" ? (
        <div className="scene-prompt">
          <h1>
            <ScanLine />
            Scene not found
          </h1>
          <a href="scene.html">
            <ArrowLeft />
            Scenes
          </a>
        </div>
      ) : error === "offline" ? (
        <div className="scene-prompt">
          <h1>
            <WifiOff />
            Offline
          </h1>
          <button onClick={retry}>Reconnect</button>
        </div>
      ) : id ? (
        <div className="scene-status">Connecting…</div>
      ) : (
        <SceneIndex onFailure={setError} />
      )}
    </div>
  );
}

export function App() {
  const hash = useSyncExternalStore(subscribe, () => location.hash.slice(1));
  const [attempt, setAttempt] = useState(0);
  return (
    <Route key={hash + ":" + String(attempt)} id={hash} retry={() => setAttempt(attempt + 1)} />
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
