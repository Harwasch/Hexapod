import {
  lazy,
  type RefObject,
  Suspense,
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import { flushSync } from "react-dom";
import {
  Camera,
  CameraOff,
  CloudOff,
  Crosshair,
  Image,
  Layers,
  QrCode,
  Rotate3d,
  WifiOff,
  X,
} from "lucide-react";
import { bars, missing, type Capabilities, type Need } from "./quality";
import { PhoneCode } from "@/scene/PhoneCode";
import { HOME } from "@/scene/home";
import { legalLinks } from "@/scene/legal";
import { Carried } from "./bearing";
import { ScanGuide } from "./ScanGuide";
import { type Access, handheld, knownPlace, openPlace, takeAccess, withoutKey } from "./access";
import { cameraless, linkOf } from "./inapp";
import { connect, FPS, type Joined, joinPlace, type Session } from "./session";
import { startXr, xrAvailable, type XrScan } from "./xr";
import { Recorder } from "./record";
import { MotionLog } from "./motionlog";
import { matrix, type SeedRow, type Upload, uploadRecording } from "./upload";

const loadAfter = () => import("./AfterScan");
const AfterScan = lazy(loadAfter);
const SignInFirst = lazy(() => import("./SignInFirst"));

type Problem = "token" | "missing" | "offline" | "camera" | "browser" | "idle";

/** Longest one scan: the recording is held in memory until it is stored. */
const MAX_SCAN_S = 600;
/** A visitor's: enough for a room, and what one free scan may cost. */
const MAX_GUEST_S = 180;
/** How often the guide looks again: quick enough to follow a turn. */
const GUIDE_MS = 80;
/** After Stop the server still has the last seconds to place, or all of a short scan if its
 * GPU was asleep. */
const LINGER_MS = 45_000;
/** A page left open lets go of the place, so nothing keeps running for it. */
const IDLE_MS = 600_000;

function guideOf(carried: Carried, s: Session | null) {
  const look = carried.look();
  return {
    heading: look?.heading ?? null,
    pitch: look?.pitch ?? null,
    turnRate: carried.turnRate,
    placed: s?.walk.placed ?? 0,
    // It records from the press, and what is seen while the GPU wakes counts too.
    track: s?.goBack ? ("lost" as const) : ("good" as const),
    tooDark: s?.tooDark ?? false,
  };
}

/** What to do now, beside the button. */
function Guide({ carried, session }: { carried: Carried; session: RefObject<Session | null> }) {
  const [now, setNow] = useState(() => guideOf(carried, null));
  useEffect(() => {
    const timer = window.setInterval(() => setNow(guideOf(carried, session.current)), GUIDE_MS);
    return () => window.clearInterval(timer);
  }, [carried, session]);
  return <ScanGuide recording {...now} />;
}

interface Asks {
  requestPermission?: () => Promise<string>;
}

const icons: Record<Need, typeof Crosshair> = {
  position: Crosshair,
  depth: Layers,
  motion: Rotate3d,
  pixels: Image,
  fps: Image,
};

function Meter({ c }: { c: Capabilities }) {
  const [open, setOpen] = useState(false);
  const level = bars(c);
  const lacking = new Set(missing(c));
  const label = `Scan quality ${String(level)} of 4`;
  return (
    <div className="cap-meter">
      <button aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 28 20" aria-hidden="true">
          {[0, 1, 2, 3].map((i) => (
            <rect
              key={i}
              x={i * 7 + 1}
              y={14 - i * 4}
              width="5"
              height={6 + i * 4}
              rx="1"
              className={i < level ? "on" : ""}
            />
          ))}
        </svg>
      </button>
      {open ? (
        <ul aria-label="What this device offers">
          {(["position", "depth", "motion", "pixels"] as const).map((need) => {
            const Icon = icons[need];
            const has = !lacking.has(need) && !(need === "pixels" && lacking.has("fps"));
            return (
              <li key={need} className={has ? "has" : "lacks"} aria-label={need}>
                <Icon />
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}

/** The finished recording going up: a ring that fills, or a warning if it failed. */
function Sending({ fraction, retry }: { fraction: number; retry: () => void }) {
  if (fraction < 0)
    return (
      <button className="cap-sending" aria-label="Upload failed. Try again" onClick={retry}>
        <CloudOff /> Retry
      </button>
    );
  const pct = Math.floor(fraction * 100);
  return (
    <div className="cap-sending" role="progressbar" aria-valuenow={pct} aria-label="Uploading">
      <svg viewBox="0 0 36 36">
        <circle cx="18" cy="18" r="15" />
        <circle
          cx="18"
          cy="18"
          r="15"
          className="on"
          pathLength={100}
          strokeDasharray={`${pct} 100`}
        />
      </svg>
      <span>Uploading {pct}%</span>
    </div>
  );
}

/** The way out of an app's own browser, which may have no camera. */
function CopyLink({ link }: { link: string }) {
  const [state, setState] = useState<"ready" | "copied" | "by-hand">("ready");
  if (state === "by-hand")
    return (
      <input
        className="cap-link"
        aria-label="Link"
        onFocus={(event) => event.currentTarget.select()}
        readOnly
        value={link}
      />
    );
  return (
    <button
      onClick={() => {
        // Some of these browsers have no clipboard either: then the link is there to select.
        void Promise.resolve()
          .then(() => navigator.clipboard.writeText(link))
          .then(
            () => setState("copied"),
            () => setState("by-hand"),
          );
      }}
    >
      {state === "copied" ? "Link copied" : "Copy link"}
    </button>
  );
}

function clock(seconds: number) {
  const m = Math.floor(seconds / 60),
    s = seconds % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/** The camera's picture now, small: what the 3D fades in over. */
function snapshot(video: HTMLVideoElement | null): string {
  if (!video?.videoWidth) return "";
  const canvas = document.createElement("canvas");
  const scale = 480 / Math.max(video.videoWidth, video.videoHeight);
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.7);
}

export function Capture() {
  // Read once: the key leaves the address. No place yet: this person came to scan their own.
  const [given] = useState(takeAccess);
  const [fresh] = useState(() => !given.placeId && location.pathname.startsWith("/scan"));
  const [access, setAccess] = useState<Access>(given);
  const id = access.placeId;
  const opening = useRef<Promise<Access> | null>(null);
  const joining = useRef<Promise<Joined> | null>(null);
  const [seated, setSeated] = useState(false);
  const [guest, setGuest] = useState(fresh);
  // A phone scans at once and shows what came of it: Stop ends the camera. Anything that
  // stands on a desk stays a camera of the place instead.
  const [walks] = useState(() => handheld());
  const visit = guest || fresh || walks;
  // The last picture, once a scan is over and its 3D takes the screen.
  const [after, setAfter] = useState<{ still: string; poses: number[][] } | null>(null);
  const poses = useRef<number[][]>([]);
  const [wide] = useState(() => fresh && !handheld());
  const [carried] = useState(() => new Carried());
  const video = useRef<HTMLVideoElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const session = useRef<Session | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const xrScan = useRef<XrScan | null>(null);
  const recorder = useRef<Recorder | null>(null);
  const felt = useRef<MotionLog | null>(null);
  const seeds = useRef<SeedRow[]>([]);
  const unsent = useRef<Upload | null>(null);
  const size = useRef<[number, number]>([0, 0]);
  const awake = useRef<WakeLockSentinel | null>(null);
  // Share of the finished recording stored: null while none is going up.
  const [sent, setSent] = useState<number | null>(null);
  const [problem, setProblem] = useState<Problem | null>(id || fresh ? null : "missing");
  const [live, setLive] = useState(false);
  const [test, setTest] = useState(false);
  const [recording, setRecording] = useState(false);
  // Set while a press waits for the server; pressing again calls it off.
  const [waiting, setWaiting] = useState<AbortController | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [caps, setCaps] = useState<Capabilities>({
    position: false,
    depth: false,
    motion: typeof DeviceMotionEvent !== "undefined",
    pixels: 0,
    fps: 0,
  });

  const [camera, setCamera] = useState(false);
  const openCamera = useCallback(async () => {
    try {
      const media = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
          frameRate: { ideal: 30 },
        },
      });
      stream.current = media;
      const settings = media.getVideoTracks()[0]?.getSettings() ?? {};
      setCaps((c) => ({
        ...c,
        pixels: Math.max(settings.width ?? 0, settings.height ?? 0),
        fps: settings.frameRate ?? 0,
      }));
      if (video.current) {
        video.current.srcObject = media;
        await video.current.play().catch(() => undefined);
      }
      // The room may have reported a sign-in or connection error during the camera prompt.
      // A successful preview clears only the camera warning.
      setProblem((current) => (current === "camera" ? null : current));
      setCamera(true);
      return true;
    } catch {
      const warning = cameraless() ? "browser" : "camera";
      setProblem((current) => current ?? warning);
      return false;
    }
  }, []);

  /** The place, made if there is none yet. Asked again only after a failure. */
  const open = useCallback(
    (signal: AbortSignal) =>
      (opening.current ??= (given.placeId ? knownPlace(given, signal) : openPlace(signal)).then(
        (place) => {
          setAccess(place);
          return place;
        },
        (reason: unknown) => {
          opening.current = null;
          throw reason;
        },
      )),
    [given],
  );
  /** This camera's seat in it. */
  const join = useCallback(
    (signal: AbortSignal) =>
      (joining.current ??= open(signal)
        .then((place) =>
          joinPlace(place, signal).catch(async (reason: unknown) => {
            if (!place.key || (reason as Error).message !== "token") throw reason;
            const own = await withoutKey(place, signal).catch(() => {
              throw reason;
            });
            opening.current = Promise.resolve(own);
            setAccess(own);
            return joinPlace(own, signal);
          }),
        )
        .then(
          (seat) => {
            setGuest(seat.guest);
            setTest(seat.test);
            setSeated(true);
            return seat;
          },
          (reason: unknown) => {
            joining.current = null;
            throw reason;
          },
        )),
    [open],
  );

  // On a computer the phone does the walking: a new place shows its code.
  useEffect(() => {
    if (!wide) return;
    const controller = new AbortController();
    void openPlace(controller.signal)
      .then((place) => location.replace("/scene.html#" + encodeURIComponent(place.placeId)))
      .catch((reason: unknown) => {
        if (!controller.signal.aborted)
          setProblem((reason as Error).message === "token" ? "token" : "offline");
      });
    return () => controller.abort();
  }, [wide]);

  // Camera preview and the live room, as soon as the page opens.
  useEffect(() => {
    if (wide || (!given.placeId && !fresh)) return;
    const controller = new AbortController();
    const { signal } = controller;
    // After the first paint: the preview fills in when the camera answers.
    const opened = Promise.resolve().then(openCamera);
    void xrAvailable().then((ok) => setCaps((c) => ({ ...c, position: ok, depth: ok })));
    void (async () => {
      // The place is made while the person answers the camera prompt. Whoever says no takes
      // none of the day's scans.
      void open(signal).catch(() => undefined);
      if (fresh && !(await opened)) return;
      const seat = await join(signal);
      const s = await connect(seat, signal);
      if (signal.aborted) return void s.close();
      session.current = s;
      setLive(true);
      if (recorder.current || !(await xrAvailable())) s.wantEstimates();
      if (recorder.current) s.setLevel("Scan");
    })().catch((reason: unknown) => {
      if (signal.aborted || (fresh && joining.current)) return;
      const kind = reason instanceof Error ? reason.message : "";
      setProblem(kind === "token" || kind === "missing" ? kind : "offline");
    });
    const motion = (event: DeviceMotionEvent) => {
      carried.turn(event.rotationRate, Date.now());
      session.current?.motion(event);
    };
    const orient = (event: DeviceOrientationEvent) => {
      carried.orient(event);
      session.current?.orient(event);
    };
    window.addEventListener("devicemotion", motion);
    window.addEventListener("deviceorientation", orient);
    return () => {
      controller.abort();
      window.removeEventListener("devicemotion", motion);
      window.removeEventListener("deviceorientation", orient);
      stream.current?.getTracks().forEach((t) => t.stop());
      void session.current?.close();
    };
  }, [given, fresh, wide, open, join, openCamera, carried]);

  // Publish the plain camera at FPS whenever WebXR is not driving the frames.
  useEffect(() => {
    const v = video.current;
    if (!live || !v) return;
    let handle = 0,
      last = 0,
      stopped = false;
    const step = (now: number) => {
      if (stopped) return;
      if (!xrScan.current && v.videoWidth && now - last >= 1000 / FPS - 2) {
        last = now;
        session.current?.push(v, v.videoWidth, v.videoHeight);
      }
      handle = v.requestVideoFrameCallback
        ? v.requestVideoFrameCallback(step)
        : requestAnimationFrame(step);
    };
    handle = v.requestVideoFrameCallback
      ? v.requestVideoFrameCallback(step)
      : requestAnimationFrame(step);
    return () => {
      stopped = true;
      if (v.cancelVideoFrameCallback) v.cancelVideoFrameCallback(handle);
      else cancelAnimationFrame(handle);
    };
  }, [live]);

  useEffect(() => {
    if (!recording) return;
    const start = Date.now();
    const timer = window.setInterval(
      () => setSeconds(Math.floor((Date.now() - start) / 1000)),
      500,
    );
    return () => window.clearInterval(timer);
  }, [recording]);

  async function start() {
    const s = session.current;
    // A visit starts at once: the recording doesn't need the room.
    if (!s && !visit) return;
    void navigator.wakeLock?.request("screen").then(
      (lock) => (awake.current = lock),
      () => undefined,
    );
    // iOS asks for motion only from a tap.
    const asks = [globalThis.DeviceMotionEvent, globalThis.DeviceOrientationEvent].flatMap(
      (kind) => (kind as unknown as Asks | undefined)?.requestPermission?.bind(kind) ?? [],
    );
    if (asks.length) {
      const answers = await Promise.all(asks.map((ask) => ask().catch(() => "denied")));
      setCaps((c) => ({ ...c, motion: answers[0] === "granted" }));
    }
    if (s && caps.position && overlay.current) {
      try {
        // The AR session needs the camera to itself.
        stream.current?.getTracks().forEach((t) => t.stop());
        xrScan.current = await startXr(
          overlay.current,
          (image, w, h, geometry) => {
            s.push(image, w, h, geometry);
            const r = recorder.current;
            if (r && geometry?.pose && geometry.k) {
              size.current = [w, h];
              const t = (Date.now() - r.startedAt) / 1000;
              poses.current.push(geometry.pose.slice());
              seeds.current.push({ t, c2w: matrix(geometry.pose), k: geometry.k });
            }
          },
          () => void stop(),
        );
        setCaps((c) => ({ ...c, depth: xrScan.current?.depth ?? false }));
      } catch {
        xrScan.current = null;
        setCaps((c) => ({ ...c, position: false, depth: false }));
        await openCamera();
      }
    }
    if (!xrScan.current && visit) s?.wantEstimates();
    else if (!xrScan.current && s) {
      const wait = new AbortController();
      setWaiting(wait);
      // Walking before the server can follow loses the start of the live view.
      s.wantEstimates();
      await s.whenReady(wait.signal);
      setWaiting(null);
      if (wait.signal.aborted) return;
    }
    const media = s && xrScan.current ? s.canvas.captureStream(FPS) : stream.current;
    seeds.current = [];
    poses.current = [];
    if (media) recorder.current = Recorder.start(media);
    if (recorder.current && video.current)
      felt.current = new MotionLog(
        recorder.current.startedAt,
        video.current,
        stream.current?.getVideoTracks()[0],
      );
    // Not `s`: the room may have opened while this waited.
    session.current?.setLevel("Scan");
    // The page after Stop, so it is there at once.
    if (visit) void loadAfter().catch(() => undefined);
    setSeconds(0);
    setRecording(true);
  }

  async function stop() {
    const s = session.current;
    s?.setLevel("Watch");
    setRecording(false);
    void awake.current?.release();
    const picture = snapshot(video.current);
    const scan = xrScan.current;
    xrScan.current = null;
    if (scan) {
      await scan.end().catch(() => undefined);
      if (!visit) await openCamera();
    }
    const r = recorder.current;
    recorder.current = null;
    const duration = r?.elapsed() ?? 0;
    const motion = felt.current?.stop() ?? null;
    felt.current = null;
    const blob = await r?.stop();
    if (r && blob?.size)
      unsent.current = {
        access,
        sensorId: "",
        recording: blob,
        startedAt: r.startedAt,
        duration,
        seeds: seeds.current,
        motion,
        width: size.current[0],
        height: size.current[1],
        onProgress: setSent,
      };
    if (visit) {
      stream.current?.getTracks().forEach((t) => t.stop());
      // Nobody watches a camera that was stopped, while its last pictures still get placed.
      void s?.hide();
      window.setTimeout(() => void s?.close(), LINGER_MS);
      setAfter({ still: picture, poses: poses.current });
    }
    await send().catch(() => undefined);
  }

  /** Upload the last recording. It stays here until storage has it, so a failure can retry. */
  const sending = useRef<Promise<void> | null>(null);
  const send = useCallback(
    () =>
      (sending.current ??= (async () => {
        const upload = unsent.current;
        if (!upload) return;
        setSent(0);
        try {
          const seat = await join(new AbortController().signal);
          await uploadRecording({ ...upload, sensorId: seat.sensorId });
          unsent.current = null;
          setSent(null);
        } catch (reason) {
          setSent(-1);
          throw reason;
        }
      })().finally(() => (sending.current = null))),
    [join],
  );

  const autoStop = useEffectEvent(() => void stop());
  useEffect(() => {
    if (recording && seconds >= (guest ? MAX_GUEST_S : MAX_SCAN_S)) autoStop();
  }, [recording, seconds, guest]);

  // Back or forward to a page the browser kept: its camera and its seat are gone. A recording
  // that isn't stored yet lives only here, so that page stays.
  const returned = useEffectEvent((event: PageTransitionEvent) => {
    if (event.persisted && !recording && !unsent.current) location.reload();
  });
  // Left with nothing to finish: its 3D goes at once, as the place that opens next needs the
  // memory (scene/main.tsx does the same on its way here).
  const [left, setLeft] = useState(false);
  const leave = useEffectEvent(() => {
    if (!recording && !unsent.current) flushSync(() => setLeft(true));
  });
  useEffect(() => {
    window.addEventListener("pageshow", returned);
    window.addEventListener("pagehide", leave);
    return () => {
      window.removeEventListener("pageshow", returned);
      window.removeEventListener("pagehide", leave);
    };
  }, []);

  // Not while there is anything still to finish.
  const busy = recording || waiting !== null || sent !== null;
  useEffect(() => {
    if (!live || busy) return;
    // A propped camera is in use. Check again in case it moves or its track ends.
    const timer = window.setInterval(() => {
      if (
        stream.current?.getVideoTracks().some((t) => t.readyState === "live") &&
        session.current?.still.fixed(Date.now())
      )
        return;
      void session.current?.close();
      stream.current?.getTracks().forEach((t) => t.stop());
      setLive(false);
      setProblem("idle");
    }, IDLE_MS);
    return () => window.clearInterval(timer);
  }, [live, busy]);

  const places = <a href="scene.html">Places</a>;
  const back = guest ? HOME : "scene.html" + (id ? "#" + encodeURIComponent(id) : "");
  if (left) return null;
  if (wide && !problem) return <div className="cap-problem" role="status" aria-label="Opening" />;
  // Signing in happens here, so this place is still the one being scanned afterwards.
  if (problem === "token" && (fresh || !access.key) && !recording && after === null)
    return (
      <Suspense>
        <SignInFirst back={fresh ? undefined : back} />
      </Suspense>
    );
  if (after !== null)
    return (
      <Suspense
        fallback={<div className="cap">{after.still && <img src={after.still} alt="" />}</div>}
      >
        <AfterScan
          access={access}
          guest={guest}
          still={after.still}
          poses={after.poses}
          sent={sent}
          finish={send}
        />
      </Suspense>
    );
  if (problem === "idle")
    return (
      <div className="cap-problem">
        <Camera />
        <span>Camera paused</span>
        <button aria-label="Continue" onClick={() => location.reload()}>
          Continue
        </button>
      </div>
    );
  if (problem === "token" && access.key)
    return (
      <div className="cap-problem">
        <QrCode />
        <span>Scan a new code</span>
        {places}
      </div>
    );
  if (problem === "browser")
    return (
      <div className="cap-problem">
        <CameraOff />
        <span>Open in your browser</span>
        <CopyLink link={linkOf(access)} />
      </div>
    );
  if (problem === "offline" && !live)
    return (
      <>
        <div className="cap-problem">
          <WifiOff />
          <span>Offline</span>
          <button onClick={() => location.reload()}>Try again</button>
        </div>
        <a className="cap-close" href={back} aria-label="Close">
          <X />
        </a>
      </>
    );
  if (problem && problem !== "camera" && !live)
    return (
      <div className="cap-problem">
        <CameraOff />
        <span>Place not found</span>
        <a href="scene.html">Places</a>
      </div>
    );

  return (
    <div
      className={"cap" + (visit ? " walks" : "")}
      ref={overlay}
      data-recording={recording || undefined}
    >
      <video ref={video} playsInline muted autoPlay aria-label="Camera" />
      {!camera && !problem && !recording && (
        <div className="cap-problem" role="status">
          <Camera />
          <span>Allow camera</span>
        </div>
      )}
      {problem === "camera" && !recording ? (
        <div className="cap-problem">
          <CameraOff />
          {typeof navigator.mediaDevices?.getUserMedia === "function" ? (
            <>
              <span>Camera access needed</span>
              <button onClick={() => location.reload()}>Try again</button>
            </>
          ) : (
            <>
              <span>Camera unsupported</span>
              {id && !access.key && !guest ? <PhoneCode id={id} unavailable={places} /> : places}
            </>
          )}
        </div>
      ) : null}
      <a className="cap-close" href={back} aria-label="Close">
        <X />
      </a>
      {test ? <div className="cap-test">Test</div> : null}
      {camera && !problem && <Meter c={caps} />}
      {(recording || (camera && !problem && sent === null)) && (
        <time className="cap-clock">{clock(recording ? seconds : 0)}</time>
      )}
      {sent !== null ? <Sending fraction={sent} retry={() => void send()} /> : null}
      {(recording || (camera && !problem)) && (
        <button
          className={"cap-record" + (recording ? " on" : waiting ? " waiting" : "")}
          aria-label={recording ? "Stop" : waiting ? "Getting ready. Cancel" : "Record"}
          aria-busy={waiting !== null}
          disabled={
            // Where the phone measures its own position, that needs the room from the start.
            (visit ? !camera || !seated || (caps.position && !live) : !live) || sent !== null
          }
          onClick={() => {
            if (waiting) waiting.abort();
            else void (recording ? stop() : start());
          }}
        >
          <span>{recording ? "Stop" : waiting ? "Cancel" : "Record"}</span>
        </button>
      )}
      {visit && !recording && camera ? (
        <p className="cap-legal">
          By scanning you accept the{" "}
          {legalLinks()
            .filter((link) => link.label !== "Report")
            .map((link, i) => (
              <span key={link.label}>
                {i ? " and " : ""}
                <a href={link.href} target="_blank" rel="noopener noreferrer">
                  {link.label}
                </a>
              </span>
            ))}
        </p>
      ) : null}
      {visit && recording ? <Guide carried={carried} session={session} /> : null}
    </div>
  );
}
