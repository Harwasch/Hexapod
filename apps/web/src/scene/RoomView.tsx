import { useEffect, useRef, useState } from "react";
import {
  Aperture,
  ArrowLeft,
  Box,
  Camera,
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

import { Timeline } from "./timeline";
import { apiBase, sceneHeaders, type Failure } from "./api";

type Session = ReturnType<typeof join>;
const layers = { Photo: Image, Mesh: Grid3x3, "Agent model": Box, Cameras: Camera, Live: Radio };
const names = Object.keys(layers) as LayerName[];
function Tile({
  sensor: s,
  session,
  cursor,
  hidden,
}: {
  sensor: Sensor;
  session: Session;
  cursor: number | null;
  hidden: boolean;
}) {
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
  const replay = useRef<HTMLCanvasElement>(null);
  const frames = useRef<{ ms: number; image: HTMLCanvasElement }[]>([]);
  useEffect(() => {
    const buffer = frames.current;
    const timer = setInterval(() => {
      const video = ref.current;
      if (!video || video.readyState < 2) return;
      const image = document.createElement("canvas");
      image.width = 240;
      image.height = 135;
      image.getContext("2d")?.drawImage(video, 0, 0, 240, 135);
      buffer.push({ ms: Date.now(), image });
      if (buffer.length > 120) buffer.shift();
    }, 500);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (cursor === null) return;
    const frame = frames.current.findLast((f) => f.ms <= cursor);
    const context = replay.current?.getContext("2d");
    context?.clearRect(0, 0, 240, 135);
    if (frame && cursor - frame.ms < 1500) context?.drawImage(frame.image, 0, 0);
  }, [cursor]);
  const phone = s.color === 0xffb400;
  return (
    <article hidden={hidden} data-level={s.level} data-sensor={s.name}>
      <h3>
        {phone ? <Smartphone color="#ffb400" /> : <Video color="#5898ff" />}
        {s.name}
        {s.simulated && <small>Simulated</small>}
      </h3>
      <div className="preview">
        <video
          ref={ref}
          muted
          playsInline
          autoPlay
          style={{ visibility: cursor === null ? "visible" : "hidden" }}
        />
        {cursor !== null && <canvas ref={replay} width="240" height="135" />}
        <span>
          <i className={s.track ? "green" : ""} />
          {cursor === null ? (s.level ?? (s.track ? "Connecting" : "Offline")) : "Replay"}
        </span>
      </div>
      {cursor === null && (
        <>
          <div className="rate">
            <Wifi />
            {s.rate.toFixed(2)} <em>Mbit/s</em>
            <button
              className="auto"
              aria-pressed={!s.pin}
              onClick={() => void session.pin(s.id, null)}
            >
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
        </>
      )}
    </article>
  );
}
function AddVisit({ id, streaming }: { id: string; streaming: boolean }) {
  const [status, setStatus] = useState("");
  async function upload(file: File) {
    setStatus("Uploading…");
    try {
      if (file.size > 3_000_000) throw Error();
      const payload: unknown = JSON.parse(await file.text());
      const response = await fetch(
        apiBase + "/places/" + encodeURIComponent(id) + "/observations",
        {
          method: "POST",
          headers: { "Content-Type": "application/json", ...sceneHeaders() },
          body: JSON.stringify(payload),
        },
      );
      if (!response.ok) throw Error();
      setStatus("Observation added");
    } catch {
      setStatus("Upload failed. Check the place and keyframe file.");
    }
  }
  return (
    <details className="add-visit">
      <summary>Add</summary>
      <p>{streaming ? "Phone live" : "Waiting for phone"}</p>
      <p>Select this place on the phone and start streaming.</p>
      <a href={"scene.html#" + encodeURIComponent(id)}>Place link</a>
      <code>{id}</code>
      <label>
        Upload posed observations
        <input
          type="file"
          accept=".json"
          disabled={status === "Uploading…"}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            if (file) void upload(file);
            event.currentTarget.value = "";
          }}
        />
      </label>
      <p>JSON with 1–7 RGB-D keyframes in place coordinates.</p>
      <span role="status">{status}</span>
    </details>
  );
}

export default function RoomView({
  initial,
  onFailure,
}: {
  initial: Snapshot;
  onFailure: (failure: Failure) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [model, setModel] = useState({
    scene: initial.scene,
    name: initial.scene.name,
    sensors: [] as Sensor[],
    status: "Connecting",
  });
  const [on, setOn] = useState<LayerName[]>(["Photo", "Mesh", "Cameras", "Live"]);
  const [cursor, setCursor] = useState<number | null>(null);
  useEffect(() => {
    if (!host.current) return;
    const session = join(
      host.current,
      initial,
      (name, sensors, status, scene) => {
        if (status !== "Online") setCursor(null);
        setModel({ name, sensors, status, scene });
      },
      onFailure,
    );
    setSession(session);
    names.forEach((n) =>
      session.view.visible(n, n === "Photo" || n === "Mesh" || n === "Cameras" || n === "Live"),
    );
    if (import.meta.env.DEV)
      Object.assign(window, {
        sceneBench: { stats: session.stats, samples: session.view.samples },
      });

    return () => {
      if (import.meta.env.DEV) Reflect.deleteProperty(window, "sceneBench");
      session.dispose();
    };
  }, [initial, onFailure]);
  const { frames, splats } = session?.view.coverage() ?? { frames: 0, splats: 0 };

  const online = model.status === "Online";
  const history = cursor !== null;
  const past = history ? session?.state.store.getState().review?.sensors : null;
  const count = past?.length ?? model.sensors.length;
  const scan = online && !model.scene.stoppedAt && model.sensors.some((s) => s.level === "Scan");
  return (
    <>
      <header>
        <a aria-label="Places" href="scene.html">
          <ArrowLeft />
        </a>
        <span className="logo">
          <ScanLine />
        </span>
        <h1>{model.name}</h1>
        <strong>
          <i className={scan ? "red" : online ? "green" : ""} />
          {history
            ? "History"
            : scan
              ? "Scan"
              : model.scene.quality && online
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
                  // Keep colour-bearing reconstructions separate from the photo.
                  const next = active
                    ? on.filter((x) => x !== n)
                    : [
                        ...on.filter((x) => {
                          if (n === "Agent model") return x !== "Photo" && x !== "Mesh";
                          if (n === "Photo" || n === "Mesh") return x !== "Agent model";
                          return true;
                        }),
                        n,
                      ];
                  names.forEach((layer) => session?.view.visible(layer, next.includes(layer)));
                  setOn(next);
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
        {(!online || (!model.sensors.length && !model.scene.version)) && (
          <div role="status" className="scene-status">
            {online ? (
              "No sensors"
            ) : model.status === "Offline" ? (
              <button onClick={() => location.reload()}>Reconnect</button>
            ) : (
              <span>Connecting…</span>
            )}
          </div>
        )}
        <button aria-label="Reset camera" className="reset" onClick={() => session?.view.reset()}>
          <Focus />
        </button>
        {on.includes("Photo") && frames > 0 && (!model.scene.stoppedAt || history) && (
          <div className="coverage">
            <span>
              <i style={{ background: provenance.observed }} />
              Observed{" "}
              <b>
                {frames} {frames === 1 ? "frame" : "frames"}
              </b>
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
        {session && !history && online && model.scene && (
          <Quality
            scene={model.scene}
            session={session}
            simulated={model.sensors.some((s) => s.simulated)}
          />
        )}
      </main>
      <aside data-count={count}>
        {!history && (
          <AddVisit
            id={model.scene.id}
            streaming={online && model.sensors.some((s) => s.color === 0xffb400 && !!s.track)}
          />
        )}
        <h2>
          Sensors <b>{count}</b>
        </h2>
        {session &&
          model.sensors.map((s) => (
            <Tile
              hidden={!on.includes("Live") || (!!past && !past.some((row) => row.id === s.id))}
              key={s.id}
              sensor={s}
              session={session}
              cursor={cursor}
            />
          ))}
      </aside>
      {session && online && model.scene && (
        <Timeline session={session} place={model.scene.id} onCursor={setCursor} />
      )}
    </>
  );
}
