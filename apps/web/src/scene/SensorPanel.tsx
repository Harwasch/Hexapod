import { stamp } from "./timeline/times";
import {
  useEffect,
  useLayoutEffect,
  useEffectEvent,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { usePhoto } from "./usePhoto";
import {
  Aperture,
  BatteryMedium,
  Drone,
  Pin,
  SlidersHorizontal,
  Smartphone,
  Video,
  Wifi,
} from "lucide-react";
import { presets, type Level } from "@twin/live";
import type { join, Sensor } from "./room";
import { display } from "./orientation";
import { usePopover } from "./usePopover";
import { isBrowserSession } from "./api";
import { isCamera } from "./devices";
import { MountEditor } from "./MountEditor";
import { Registration } from "./Observe";
import { CameraSpot } from "./CameraSpot";
import { calibrated } from "./layers/liveLens";
import { Busy } from "./Status";
type Session = ReturnType<typeof join>;
export function SensorPanel({
  spots,
  reportReplay,
  dismiss,
  enlarge,
  expanded,
  editing,
  edit,
  sensor: s,
  members,
  session,
  cursor,
  hidden,
  tint,
}: {
  spots: boolean;
  reportReplay?: (id: string, hasFrame: boolean) => void;
  dismiss: () => void;
  enlarge: () => void;
  expanded: boolean;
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
  // The sensor survives closing the camera or visiting the past. Only Save
  // and Cancel end an adjustment.
  const draft = useRef<number[] | null>(null);
  useLayoutEffect(() => {
    if (expanded && cursor === null && !editing && draft.current) edit(true);
  }, [expanded, cursor, editing, edit]);
  const ref = useRef<HTMLVideoElement>(null);
  const [frame, setFrame] = useState<{ track: Sensor["track"]; width: number; height: number }>();
  const size = frame && s.track && frame.track === s.track ? frame : { width: 0, height: 0 };
  const rotation = display(s.rotation, size.width, size.height);
  const sideways = rotation === 90 || rotation === 270;
  const drone = s.drone;
  const latest = drone?.frame;
  const telemetry = latest?.drone;
  const version =
    latest?.class === "keyframe" && cursor === null && !hidden ? latest.version : undefined;
  const decoded = usePhoto(session, version, telemetry?.leg, telemetry?.capturedMs);
  const photo =
    decoded && decoded.leg === telemetry?.leg && version !== undefined && decoded.version <= version
      ? decoded
      : undefined;
  const delayed =
    photo?.capturedMs !== undefined && telemetry && telemetry.capturedMs - photo.capturedMs >= 3000;
  const aspect = photo
    ? photo.aspect
    : size.width && size.height && cursor === null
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
    if (!s.replayable || !s.track || !s.fresh) return;
    const timer = setInterval(() => {
      const video = ref.current;
      if (!video || video.readyState < 2 || !video.videoWidth || video.paused) return;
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
    };
  }, [s.replayable, s.fresh, s.track]);
  // A tile is only as current as its actual replay buffer. Do not pause
  // the underlying player or show its latest frame in place of a missing one.
  const [picture, setPicture] = useState<number>();
  useLayoutEffect(() => {
    if (cursor === null) return;
    const frame = frames.current.findLast((f) => f.ms <= cursor);
    const canvas = replay.current;
    if (!frame || cursor - frame.ms >= 1500 || !canvas || !s.replayable || hidden) {
      if (expanded) dismiss();
      return;
    }
    canvas.width = frame.image.width;
    canvas.height = frame.image.height;
    canvas.getContext("2d")?.drawImage(frame.image, 0, 0);
    setPicture(cursor);
  }, [cursor, s.replayable, hidden, expanded, dismiss]);
  const available = cursor !== null && picture === cursor;
  useLayoutEffect(() => {
    if (!available) return;
    reportReplay?.(s.id, true);
    return () => reportReplay?.(s.id, false);
  }, [s.id, available, reportReplay]);
  const {
    ref: panel,
    open: details,
    setOpen: setDetails,
  } = usePopover<HTMLElement>(".device-sheet");
  useEffect(() => {
    if (!expanded) setDetails(false);
  }, [expanded, setDetails]);
  // A calibration is immutable within its version. Sensor stats refresh much
  // more often, and must never restart a flight.
  const calibration = s.calibration;
  const visit =
    expanded && !editing && cursor === null && calibrated(calibration) ? calibration : null;
  const fly = useEffectEvent(() => (visit ? session.view.visit(visit.pose) : undefined));
  useEffect(() => fly(), [visit?.version, session, s.id]);
  const fresh = s.fresh && !delayed;
  const offline = !fresh && !photo && cursor === null;
  const seen = Math.max(
    ...members.map((m) => m.lastSeen ?? 0),
    ...session.state.store
      .getState()
      .scans.filter((scan) => members.some((m) => m.id === scan.sensorId))
      .map((scan) => Date.parse(scan.stoppedAt ?? scan.startedAt)),
  );
  const last = seen ? new Date(seen) : undefined;
  const phone = s.color === 0xffb400;
  const enlarged = expanded && !editing && !details && !offline && (!!aspect || available);
  if (drone && cursor !== null) return null;

  return (
    <article
      ref={panel}
      className={offline ? "offline-device" : undefined}
      data-expanded={expanded}
      data-enlarged={enlarged || undefined}
      hidden={hidden || (cursor !== null && !available)}
      data-signal={delayed && s.fresh ? "stale" : drone?.signal}
      data-level={s.level}
      data-sensor={s.name}
    >
      {spots && !hidden && cursor === null && calibrated(calibration) && (
        <CameraSpot
          session={session}
          name={s.name}
          pose={calibration.pose}
          tile={panel}
          enlarge={enlarge}
        />
      )}
      <h3>
        {(!expanded || enlarged) && fresh && cursor === null && (
          <i className="live-dot" aria-label="Live" />
        )}
        {expanded &&
          !enlarged &&
          (drone ? (
            <Drone />
          ) : phone ? (
            <Smartphone color={`var(${tint})`} />
          ) : (
            <Video color={`var(${tint})`} />
          ))}
        <span className="device-name" title={s.name}>
          {s.name}
        </span>
        {s.simulated && <small>Simulated</small>}
        {drone && (
          <span className="flight-state" role="status">
            {delayed && s.fresh ? "Stale" : drone.label}
          </span>
        )}
        {expanded && !drone && cursor === null && (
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
        hidden={offline || (cursor === null && !size.width && !photo)}
        data-rotation={rotation}
        style={aspect ? ({ "--aspect": aspect } as CSSProperties) : undefined}
        data-portrait={!!aspect && aspect < 1}
      >
        {expanded && (
          <button className="close-preview" aria-label="Close picture" onClick={dismiss} />
        )}
        {drone ? (
          <>
            {photo && <img src={photo.src} alt={s.name} />}
            {telemetry?.batteryPercent != null && (
              <span className="flight-battery">
                <BatteryMedium />
                {Math.round(telemetry.batteryPercent)}%
              </span>
            )}
          </>
        ) : (
          <video
            ref={ref}
            muted
            playsInline
            autoPlay
            style={{ visibility: cursor === null ? "visible" : "hidden" }}
          />
        )}
        {cursor !== null && (
          <canvas
            aria-label={available ? "Replay" : undefined}
            ref={replay}
            width="240"
            height="135"
          />
        )}
        {expanded && available && <span>Replay</span>}
      </div>
      <button
        hidden={expanded}
        className="camera-open"
        aria-label={"Enlarge " + s.name}
        aria-haspopup="dialog"
        onClick={(event) => {
          event.currentTarget.focus();
          enlarge();
        }}
      />
      {/* The track is here, its first frame not yet: hold the preview's place. */}
      {!offline && cursor === null && !!s.track && !size.width && (
        <Busy label="Waiting for video" className="preview-wait" />
      )}
      {!drone && cursor === null && (
        <div className="last-seen" hidden={enlarged || (!expanded && !offline)}>
          <i aria-label={fresh ? "Online" : "Offline"} className={fresh ? "online" : ""} />
          <time title={last && stamp(last.getTime())} aria-label="Last seen">
            {fresh ? "Live" : last ? stamp(last.getTime()) : null}
          </time>
        </div>
      )}
      {!drone && !phone && cursor === null && (
        <div className="placement-status" hidden={!expanded || enlarged}>
          <Registration sensor={s} />
          {!hidden &&
            isCamera(s.kind) &&
            !isBrowserSession() &&
            (s.kind !== "browser" || s.fixed === true) &&
            (editing ? (
              <MountEditor
                session={session}
                sensor={s}
                draft={draft}
                close={() => {
                  draft.current = null;
                  edit(false);
                }}
              />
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
      {!drone && expanded && cursor === null && (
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
