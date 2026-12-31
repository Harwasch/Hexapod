import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Maximize2, Aperture, Pin, SlidersHorizontal, Smartphone, Video, Wifi } from "lucide-react";
import { presets, type Level } from "@twin/live";
import type { join, Sensor } from "./room";
import { display } from "./orientation";
import { usePopover } from "./usePopover";
import { isBrowserSession } from "./api";
import { isCamera } from "./devices";
import { MountEditor } from "./MountEditor";
import { Registration } from "./Observe";
import { Busy } from "./Status";
type Session = ReturnType<typeof join>;
export function SensorPanel({
  picture,
  editing,
  edit,
  sensor: s,
  members,
  session,
  cursor,
  hidden,
  tint,
}: {
  picture?: (button: HTMLButtonElement) => void;
  editing: boolean;
  edit: (active: boolean) => void;
  sensor: Sensor;
  members: Sensor[];
  session: Session;
  cursor: number | null;
  hidden: boolean;
  /** This device's colour on the timeline. */
  tint: string;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [frame, setFrame] = useState<{ track: Sensor["track"]; width: number; height: number }>();
  const size = frame && s.track && frame.track === s.track ? frame : { width: 0, height: 0 };
  const rotation = display(s.rotation, size.width, size.height);
  const sideways = rotation === 90 || rotation === 270;
  const aspect =
    size.width && size.height && cursor === null
      ? sideways
        ? size.height / size.width
        : size.width / size.height
      : undefined;
  useEffect(() => {
    const v = ref.current;
    const track = s.track;
    if (!v || !track) return;
    const measure = () => setFrame({ track, width: v.videoWidth, height: v.videoHeight });
    v.addEventListener("resize", measure);
    v.addEventListener("loadedmetadata", measure);
    track.attach(v);
    // Muted autoplay may wait for visibility. The stage needs hidden streams too.
    if (v.srcObject && v.paused) void v.play().catch(() => undefined);
    session.view.video(s.id, v);
    return () => {
      v.removeEventListener("resize", measure);
      v.removeEventListener("loadedmetadata", measure);
      session.view.video(s.id, undefined);
      track.detach(v);
      // A detached player can retain its last decoded frame.
      v.srcObject = null;
      setFrame(undefined);
    };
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
  const { ref: panel, open: details, setOpen: setDetails } = usePopover<HTMLElement>();
  const fresh = s.fresh;
  const offline = !fresh && cursor === null;
  const seen = Math.max(
    ...members.map((m) => m.lastSeen ?? 0),
    ...session.state.store
      .getState()
      .scans.filter((scan) => members.some((m) => m.id === scan.sensorId))
      .map((scan) => Date.parse(scan.stoppedAt ?? scan.startedAt)),
  );
  const last = seen ? new Date(seen) : undefined;
  const phone = s.color === 0xffb400;
  if (s.drone) return hidden || cursor !== null ? null : s.drone();
  return (
    <article
      ref={panel}
      className={offline ? "offline-device" : undefined}
      data-picture={picture ? true : undefined}
      hidden={hidden}
      data-level={s.level}
      data-sensor={s.name}
    >
      <h3>
        {phone ? <Smartphone color={tint} /> : <Video color={tint} />}
        <span className="device-name" title={s.name}>
          {s.name}
        </span>
        {s.simulated && <small>Simulated</small>}
        {cursor === null && (
          <button
            className="sensor-toggle"
            title="Sensor details"
            aria-label="Sensor details"
            aria-expanded={details}
            onClick={() => setDetails(!details)}
          >
            <SlidersHorizontal />
          </button>
        )}
      </h3>
      <div
        className="preview"
        hidden={offline || (cursor === null && !size.width)}
        data-rotation={rotation}
        style={aspect ? ({ "--aspect": aspect } as CSSProperties) : undefined}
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
        {cursor !== null && <span>{s.bridge ? "Live only" : "Replay"}</span>}
      </div>
      {picture && !!size.width && (
        <button
          className="camera-open"
          aria-label={"Enlarge " + s.name}
          aria-haspopup="dialog"
          onClick={(event) => picture(event.currentTarget)}
        >
          {s.simulated && <small>Simulated</small>}
          <Maximize2 />
        </button>
      )}
      {/* The track is here, its first frame not yet: hold the preview's place. */}
      {!offline && cursor === null && !!s.track && !size.width && (
        <Busy label="Waiting for video" className="preview-wait" />
      )}
      {cursor === null && (
        <div className="last-seen">
          <i aria-label={fresh ? "Online" : "Offline"} className={fresh ? "green" : ""} />
          <time title={last?.toLocaleString()} aria-label="Last seen">
            {fresh
              ? "Now"
              : (last?.toLocaleString(undefined, {
                  month: "short",
                  day: "numeric",
                  hour: "numeric",
                  minute: "2-digit",
                }) ?? "—")}
          </time>
        </div>
      )}
      {!phone && cursor === null && (
        <div className="placement-status">
          <Registration sensor={s} />
          {!hidden &&
            isCamera(s.kind) &&
            !isBrowserSession() &&
            (s.kind !== "browser" || s.fixed === true) &&
            (editing ? (
              <MountEditor session={session} sensor={s} close={() => edit(false)} />
            ) : (
              <button
                onClick={() => {
                  setDetails(false);
                  edit(true);
                }}
              >
                Adjust camera
              </button>
            ))}
        </div>
      )}
      {cursor === null && (
        <div className="sensor-detail" hidden={!details}>
          <div className="rate">
            <Wifi />
            {s.rate.toFixed(2)} <em>Mbit/s</em>
            <button
              disabled={!s.track}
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
                disabled={!s.track}
                aria-pressed={l === s.pin}
                className={s.level === l ? "current" : ""}
                onClick={() => void session.pin(s.id, l)}
              >
                {l}
              </button>
            ))}
          </div>
        </div>
      )}
    </article>
  );
}
