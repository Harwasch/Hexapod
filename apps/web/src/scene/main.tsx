import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Aperture,
  ArrowLeft,
  Box,
  Camera,
  Clock3,
  Focus,
  Grid3x3,
  Image,
  Layers3,
  Pin,
  Radio,
  ScanLine,
  Smartphone,
  Video,
  Wifi,
} from "lucide-react";
import { presets, type Level } from "@twin/live";
import { join, type Sensor } from "./room";
import { provenance } from "./store";
import type { LayerName } from "./stage";
import { Quality, Registration } from "./Observe";
import type { Snapshot } from "./store";
import "./scene.css";

type Session = ReturnType<typeof join>;
const layers = { Photo: Image, Mesh: Grid3x3, "Agent model": Box, Cameras: Camera, Live: Radio };
const names = Object.keys(layers) as LayerName[];
function Tile({ sensor: s, session }: { sensor: Sensor; session: Session }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const v = ref.current;
    if (v && s.track) {
      const t = s.track;
      t.attach(v);
      session.view.video(s.id, v);
      return () => {
        t.detach(v);
      };
    }
  }, [s.id, s.track, session]);
  const phone = s.color === 0xffb400;
  return (
    <article data-level={s.level} data-sensor={s.name}>
      <h3>
        {phone ? <Smartphone color="#ffb400" /> : <Video color="#5898ff" />}
        {s.name}
        {s.simulated && <small>Simulated</small>}
      </h3>
      <div className="preview">
        <video ref={ref} muted playsInline autoPlay />
        <span>
          <i className={s.track ? "green" : ""} />
          {s.level ?? "Offline"}
        </span>
      </div>
      <div className="rate">
        <Wifi />
        {s.rate.toFixed(2)} <em>Mbit/s</em>
        <button className="auto" aria-pressed={!s.pin} onClick={() => void session.pin(s.id, null)}>
          {s.pin ? <Pin /> : <Aperture />}Auto
        </button>
      </div>
      <div className="levels">
        {(Object.keys(presets) as Level[]).map((l) => (
          <button
            key={l}
            aria-pressed={l === s.pin}
            className={s.level === l ? "current" : ""}
            onClick={() => void session.pin(s.id, l)}
          >
            {l}
          </button>
        ))}
      </div>
      {!phone && <Registration sensor={s} />}
    </article>
  );
}
const format = (ms: number) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
export function App() {
  const host = useRef<HTMLDivElement>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [model, setModel] = useState({
    scene: undefined as Snapshot["scene"] | undefined,
    name: "Scene",
    sensors: [] as Sensor[],
    status: "Connecting",
  });
  const [on, setOn] = useState<LayerName[]>(["Photo", "Cameras"]);
  const [start] = useState(Date.now);
  const [cursor, setCursor] = useState<number | null>(null);
  const [now, setNow] = useState(start);
  useEffect(() => {
    if (!host.current) return;
    const session = join(host.current, location.hash.slice(1), (name, sensors, status, scene) =>
      setModel({ name, sensors, status, scene }),
    );
    setSession(session);
    names.forEach((n) => session.view.visible(n, n === "Photo" || n === "Cameras"));
    if (import.meta.env.DEV)
      Object.assign(window, {
        sceneBench: { stats: session.stats, samples: session.view.samples },
      });
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(timer);
      session.dispose();
    };
  }, []);
  function seek(t: number | null) {
    setCursor(t);
    session?.view.seek(t);
  }
  const { frames, splats } = session?.view.coverage() ?? { frames: 0, splats: 0 };

  const scan = !model.scene?.stoppedAt && model.sensors.some((s) => s.level === "Scan");
  return (
    <>
      <header>
        <a aria-label="Scans" href="view.html">
          <ArrowLeft />
        </a>
        <span className="logo">
          <ScanLine />
        </span>
        <h1>{model.name}</h1>
        <strong>
          <i className={scan ? "red" : model.status === "Online" ? "green" : ""} />
          {scan
            ? "Scan"
            : model.scene?.quality && model.status === "Online"
              ? "Observe"
              : model.status}
        </strong>
        <nav>
          {names.map((n) => {
            const Icon = layers[n];
            const active = on.includes(n);
            return (
              <button
                key={n}
                aria-pressed={active}
                onClick={() => {
                  session?.view.visible(n, !active);
                  setOn(active ? on.filter((x) => x !== n) : [...on, n]);
                }}
              >
                <Icon />
                {n}
              </button>
            );
          })}
        </nav>
      </header>
      <main>
        <div className="stage" ref={host} />
        <button aria-label="Reset camera" className="reset" onClick={() => session?.view.reset()}>
          <Focus />
        </button>
        {on.includes("Photo") && frames > 0 && (
          <div className="coverage">
            <span>
              <i style={{ background: provenance.observed }} />
              Observed <b>{frames} frames</b>
            </span>
            {splats > 0 && (
              <span>
                <i style={{ background: provenance.inferred }} />
                Inferred <b>{splats.toLocaleString()} splats</b>
              </span>
            )}
          </div>
        )}
        <div className="scale">
          <Layers3 /> 0.5 m
        </div>
        {session && model.scene && <Quality scene={model.scene} session={session} />}
      </main>
      <aside>
        <h2>
          Sensors <b>{model.sensors.length}</b>
        </h2>
        {session && model.sensors.map((s) => <Tile key={s.id} sensor={s} session={session} />)}
      </aside>
      <footer>
        <Clock3 />
        <time>{format(cursor ?? now)}</time>
        <input
          aria-label="Time"
          type="range"
          min={start}
          max={now}
          value={cursor ?? now}
          onChange={(e) => seek(+e.target.value === now ? null : +e.target.value)}
        />
        <button aria-pressed={cursor === null} onClick={() => seek(null)}>
          <i className="red" />
          Now
        </button>
      </footer>
    </>
  );
}
const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
