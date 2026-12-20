import { useEffect, useState } from "react";
import { ScanLine } from "lucide-react";
import type { Capture, SiteSummary } from "@twin/contracts";
import { apiBase, failure, read, sceneBase, type Failure } from "./api";
import type { Snapshot } from "./store";

type Scene = Snapshot["scene"];
const date = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
});

async function thumbnails(scenes: Scene[], signal: AbortSignal) {
  const wanted = new Set(scenes.flatMap((s) => (s.captureId ? [s.captureId] : [])));
  const images = new Map<string, string>();
  if (!wanted.size) return images;
  const sites = await read<SiteSummary[]>(apiBase + "/sites", signal);
  const urls = new Map(sites.map((site) => [site.id, site.thumbnailUrl]));
  for (let offset = 0; wanted.size; offset += 200) {
    const captures = await read<Capture[]>(
      apiBase + "/captures?limit=200&offset=" + String(offset),
      signal,
    );
    for (const capture of captures) {
      if (!wanted.delete(capture.id)) continue;
      const url = capture.siteId && urls.get(capture.siteId);
      if (url) images.set(capture.id, url);
    }
    if (captures.length < 200) break;
  }
  return images;
}

function useActive(enabled: boolean, onFailure: (failure: Failure) => void) {
  const [active, setActive] = useState<string[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let request: AbortController | undefined;
    let timer: number | undefined;
    async function poll() {
      const { signal } = (request = new AbortController());
      try {
        const ids = await read<string[]>(apiBase + "/scenes/active", signal);
        if (!signal.aborted) setActive(ids);
      } catch (error) {
        if (signal.aborted) return;
        if (failure(error) === "token") return onFailure("token");
        // Discovery can be down while recorded scenes are still available.
        setActive([]);
      }
      if (!signal.aborted) timer = window.setTimeout(poll, 5000);
    }
    function stop() {
      request?.abort();
      window.clearTimeout(timer);
    }
    function visibility() {
      stop();
      if (!document.hidden) void poll();
    }
    visibility();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [enabled, onFailure]);
  return active;
}

export function SceneIndex({ onFailure }: { onFailure: (failure: Failure) => void }) {
  const [scenes, setScenes] = useState<Scene[]>();
  const [images, setImages] = useState(new Map<string, string>());
  const [simulated, setSimulated] = useState(new Set<string>());
  const active = useActive(!!scenes?.length, onFailure);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      const rows = await read<Scene[]>(apiBase + "/scenes", signal);
      if (signal.aborted) return;
      setScenes(rows.sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt)));
      void thumbnails(rows, signal)
        .then(setImages)
        .catch(() => {
          // The public catalog is optional. Keep the plain tiles.
        });
      // Simulation is recorded per sensor. Bound roster requests independently of room size.
      const queue = rows.values();
      async function rosters() {
        for (const { id } of queue) {
          if (signal.aborted) return;
          const sensors = await read<Snapshot["sensors"]>(sceneBase(id) + "/sensors", signal);
          if (sensors.some((sensor) => sensor.simulated))
            setSimulated((current) => new Set(current).add(id));
        }
      }
      await Promise.all(Array.from({ length: Math.min(rows.length, 4) }, rosters));
    }
    void load().catch((error: unknown) => {
      if (!signal.aborted) onFailure(failure(error));
    });
    return () => controller.abort();
  }, [onFailure]);

  if (!scenes) return <div className="scene-status">Connecting…</div>;
  if (!scenes.length) return <h1 className="scene-prompt">No scenes</h1>;
  return (
    <>
      <h1>
        <span className="logo">
          <ScanLine />
        </span>
        Scenes
      </h1>
      <ul className="scene-cards">
        {scenes.map((scene) => {
          const image = scene.captureId && images.get(scene.captureId);
          return (
            <li key={scene.id}>
              <a href={"scene.html#" + encodeURIComponent(scene.id)}>
                <div className="scene-thumbnail">
                  {image && (
                    <img
                      src={image}
                      alt=""
                      loading="lazy"
                      onError={(event) => {
                        event.currentTarget.hidden = true;
                      }}
                    />
                  )}
                  {active.includes(scene.id) && (
                    <span className="scene-live">
                      <i />
                      Live
                    </span>
                  )}
                </div>
                <div className="scene-meta">
                  <h2>{scene.name}</h2>
                  {simulated.has(scene.id) && <small>Simulated</small>}
                  <time dateTime={scene.createdAt}>{date.format(new Date(scene.createdAt))}</time>
                </div>
              </a>
            </li>
          );
        })}
      </ul>
    </>
  );
}
