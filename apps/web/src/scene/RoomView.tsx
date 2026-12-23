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
  Scissors,
  Trash2,
  Smartphone,
  Video,
  Wifi,
  Upload,
  Check,
  CircleAlert,
} from "lucide-react";
import { presets, type Level } from "@twin/live";
import { join, type Sensor } from "./room";
import { provenance } from "./store";
import type { LayerName } from "./stage";
import { Quality, Registration } from "./Observe";
import type { Snapshot } from "./store";

import { Timeline } from "./timeline";
import { apiBase, sceneHeaders, type Failure } from "./api";
import { display } from "./orientation";
import { devices } from "./devices";
import { trash, UNDO_KEY } from "./trash";
import { Tapo } from "./Tapo";
import { Confirm } from "./Confirm";
import { PairCode } from "./Pairing";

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
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    const measure = () => setSize({ width: v.videoWidth, height: v.videoHeight });
    v.addEventListener("resize", measure);
    v.addEventListener("loadedmetadata", measure);
    return () => {
      v.removeEventListener("resize", measure);
      v.removeEventListener("loadedmetadata", measure);
    };
  }, []);
  const rotation = display(s.rotation, size.width, size.height);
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
    if (!s.replayable) return;
    const timer = setInterval(() => {
      const video = ref.current;
      if (!video || video.readyState < 2) return;
      const image = document.createElement("canvas");
      // The browser applies WebRTC rotation metadata to the <video>, and
      // drawImage reads that upright frame. Keep its shape.
      const tall = video.videoHeight > video.videoWidth;
      image.width = tall ? 135 : 240;
      image.height = tall ? 240 : 135;
      image.getContext("2d")?.drawImage(video, 0, 0, image.width, image.height);
      buffer.push({ ms: Date.now(), image });
      if (buffer.length > 120) buffer.shift();
    }, 500);
    return () => {
      clearInterval(timer);
      buffer.length = 0;
    };
  }, [s.replayable]);
  useEffect(() => {
    if (cursor === null) return;
    const frame = frames.current.findLast((f) => f.ms <= cursor);
    const context = replay.current?.getContext("2d");
    const canvas = replay.current;
    if (canvas && frame) {
      canvas.width = frame.image.width;
      canvas.height = frame.image.height;
    }
    context?.clearRect(0, 0, canvas?.width ?? 240, canvas?.height ?? 135);
    if (frame && cursor - frame.ms < 1500) context?.drawImage(frame.image, 0, 0);
  }, [cursor]);
  const fresh = s.fresh;
  const phone = s.color === 0xffb400;
  return (
    <article hidden={hidden} data-level={s.level} data-sensor={s.name}>
      <h3>
        {phone ? <Smartphone color="#ffb400" /> : <Video color="#5898ff" />}
        {s.name}
        {s.simulated && <small>Simulated</small>}
      </h3>
      <div
        className="preview"
        data-rotation={rotation}
        data-portrait={size.height > size.width || rotation === 90 || rotation === 270}
      >
        <video
          ref={ref}
          muted
          playsInline
          autoPlay
          style={{ visibility: cursor === null ? "visible" : "hidden" }}
        />
        {cursor !== null && <canvas ref={replay} width="240" height="135" />}
        <span>
          <i aria-label={fresh ? "Online" : "Offline"} className={fresh ? "green" : "red"} />
          {cursor === null
            ? fresh
              ? (s.level ?? "Connecting")
              : "Offline"
            : s.bridge
              ? "Live only"
              : "Replay"}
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
function AddVisit({ id, phone }: { id: string; phone: boolean }) {
  const [status, setStatus] = useState<"" | "busy" | "done" | "failed">("");
  async function upload(file: File) {
    setStatus("busy");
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
      setStatus("done");
    } catch {
      setStatus("failed");
    }
  }
  // Ask for a code only once Add is opened: a new code retires the place's last one.
  const [open, setOpen] = useState(false);
  return (
    <details className="add-visit" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Add</summary>
      {open && !phone && <PairCode placeId={id} />}
      <label>
        <Upload />
        Observations
        <input
          type="file"
          accept=".json"
          disabled={status === "busy"}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            if (file) void upload(file);
            event.currentTarget.value = "";
          }}
        />
      </label>
      <span role="status" aria-label={status || undefined}>
        {status === "done" ? <Check /> : status === "failed" ? <CircleAlert /> : null}
      </span>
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
  // Cut walls by default: from the default view outside the room, walls and
  // ceiling otherwise hide every photo inside it.
  const [cut, setCut] = useState(true);
  const [deleting, setDeleting] = useState(false);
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
    session.view.cutaway(true);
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
  const groups = devices(model.sensors);
  const count = past ? devices(past).length : groups.length;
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
        <button
          className="delete-place"
          aria-label="Delete place"
          title="Delete place"
          onClick={() => setDeleting(true)}
        >
          <Trash2 />
        </button>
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
                data-layer={n}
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
              <PairCode placeId={model.scene.id} large fallback="No sensors" />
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
        <button
          aria-label="Cutaway"
          title="Cutaway"
          aria-pressed={cut}
          className="cutaway"
          onClick={() => {
            session?.view.cutaway(!cut);
            setCut(!cut);
          }}
        >
          <Scissors />
        </button>
        {deleting && (
          <Confirm
            title={"Delete " + model.name + "?"}
            onClose={() => setDeleting(false)}
            onConfirm={async () => {
              await trash.place(model.scene.id);
              sessionStorage.setItem(
                UNDO_KEY,
                JSON.stringify({ id: model.scene.id, name: model.name }),
              );
              location.assign("scene.html");
            }}
          />
        )}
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
            phone={online && model.sensors.some((s) => s.color === 0xffb400 && !!s.track)}
          />
        )}
        {!history && (
          <Tapo
            key={String(model.sensors.some((s) => s.bridge))}
            id={model.scene.id}
            paired={model.sensors.some((s) => s.bridge)}
          />
        )}
        <h2>
          Sensors <b>{count}</b>
        </h2>
        {session &&
          groups.map(({ primary: s, members }) => (
            <Tile
              hidden={
                !on.includes("Live") ||
                (!!past && !past.some((row) => members.some((m) => m.id === row.id)))
              }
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
