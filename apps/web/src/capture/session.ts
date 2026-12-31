import { consent, guestRecording } from "@/account/choices";
import {
  ConnectionState,
  LocalVideoTrack,
  Room,
  RoomEvent,
  Track,
  type RemoteParticipant,
} from "livekit-client";
import { Dial, encode } from "@twin/live";
import { apiBase } from "@/scene/api";
import { type Access, accessHeaders } from "./access";
import { type Tilt, upright } from "./bearing";
import { encoderColor, lumaPrint, printBase64 } from "./print";
import { Readiness } from "./ready";
import { Stillness } from "./still";

/** One browser's camera publishing into a place's live room as a sensor.
 *
 * The browser draws each camera frame onto a canvas and publishes the canvas, so the
 * pixels the encoder gets are exactly the pixels it printed for that frame's notice
 * (`frame` with `ms`, `k` and `print`). The live builder and the vision worker pair
 * decoded frames to notices by that print, as they do for the iPhone. Where WebXR gives
 * a metric camera position and depth, `pose` and `depth` go out in the phone's own v1
 * packets; elsewhere the vision worker estimates them from the video.
 */

const encoder = new TextEncoder(),
  decoder = new TextDecoder();
/** Longer side of the published frame. The live builder works at 640 px. */
export const LONG_SIDE = 1280;
/** Frames a second published while scanning. */
export const FPS = 15;
const PRINT_WIDTH = 320;
const CONNECT_MS = 75_000;
/** A phone or laptop camera's horizontal field of view, before anything better is known. */
const FOV_DEG = 66;

export interface Grant {
  url: string;
  token: string;
  identity: string;
}
export interface Joined {
  sensorId: string;
  grant: Grant;
  /** On for the owner only, not for customers yet. */
  test: boolean;
  /** A visitor's place, not an account's. */
  guest: boolean;
}

export function deviceId(storage: Storage | undefined = globalThis.localStorage): string {
  const key = "worldops.camera.device";
  try {
    const known = storage?.getItem(key);
    if (known && /^[A-Za-z0-9_-]{16,64}$/.test(known)) return known;
    const fresh = crypto.randomUUID();
    storage?.setItem(key, fresh);
    return fresh;
  } catch {
    return crypto.randomUUID();
  }
}

export async function joinPlace(access: Access, signal?: AbortSignal): Promise<Joined> {
  if (!access.key) await consent("recording");
  const response = await fetch(
    apiBase + "/places/" + encodeURIComponent(access.placeId) + "/browser-camera",
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
        ...accessHeaders(access),
        ...(access.key && (await guestRecording())),
      },
      body: JSON.stringify({ device: deviceId(), name: deviceName() }),
    },
  );
  if (response.status === 401 || response.status === 403) throw Error("token");
  if (response.status === 404) throw Error("missing");
  // The day's share of visitors' scans is used: an account has its own.
  if (response.status === 429) throw Error("token");
  if (!response.ok) throw Error("offline");
  return (await response.json()) as Joined;
}

function deviceName() {
  const ua = navigator.userAgent;
  if (ua.includes("Android")) return "Android camera";
  if (/iPhone|iPad/.test(ua)) return "iPhone camera";
  return "Browser camera";
}

/** The place's live room sleeps when nobody is there, and takes up to a minute to start. */
export async function connect(joined: Joined, signal: AbortSignal): Promise<Session> {
  const until = Date.now() + CONNECT_MS;
  for (let wait = 1000; ; wait = Math.min(wait * 2, 8000)) {
    const session = new Session(joined);
    try {
      await session.connect();
      signal.throwIfAborted();
      return session;
    } catch (reason) {
      void session.close();
      if (signal.aborted || Date.now() > until) throw reason;
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
  }
}

/** Mean of the green channel, which is most of what an eye calls bright. */
export function brightness(rgba: ArrayLike<number>): number {
  let sum = 0,
    count = 0;
  for (let i = 1; i < rgba.length; i += 64) {
    sum += rgba[i] ?? 0;
    count++;
  }
  return count ? sum / count : 255;
}

/** Normalized [fx/w, fy/h, cx/w, cy/h] for a frame of this size and field of view. */
export function lens(width: number, height: number, fovDeg = FOV_DEG): number[] {
  // The field of view belongs to the camera's longer side, whichever way it is held.
  const long = Math.max(width, height);
  const f = long / 2 / Math.tan((fovDeg * Math.PI) / 360);
  return [f / width, f / height, 0.5, 0.5];
}

/** The size to publish: the camera's aspect, longer side at most LONG_SIDE, even. */
export function frameSize(width: number, height: number, limit = LONG_SIDE): [number, number] {
  const scale = Math.min(1, limit / Math.max(width, height));
  const even = (n: number) => Math.max(2, Math.round((n * scale) / 2) * 2);
  return [even(width), even(height)];
}

export type Level = "Idle" | "Watch" | "Scan";

export interface Geometry {
  /** Camera-to-place translation xyz and unit quaternion xyzw, metres (WebXR). */
  pose?: number[];
  /** Normalized intrinsics for this frame, when the device reports them. */
  k?: number[];
  /** Axial depth in mm, row major, 0 missing, aligned to the frame. */
  depth?: { width: number; height: number; mm: Uint16Array };
}

/** How the walk goes, for the person holding the phone. */
export interface Walk {
  /** Pictures already turned into 3D. */
  placed: number;
  track: "starting" | "good" | "lost";
}

/** How long to ask someone to go back. The recording is fine without, so the finished 3D is too. */
export const LOST_MS = 10_000;

/** Older than this, an orientation no longer says which way a gravity reading points. */
const TILT_MS = 1000;
/** Mean brightness, 0 to 255, below which a room is too dark to follow. */
const DARK = 32;

export class Session {
  readonly room = new Room({ adaptiveStream: false, dynacast: false });
  readonly canvas = document.createElement("canvas");
  private readonly small = document.createElement("canvas");
  private track: LocalVideoTrack | undefined;
  private readonly dial = new Dial("Watch");
  private lastIdle = -Infinity;
  private get level() {
    return this.dial.step(performance.now(), 0);
  }
  private budgetTimer = 0;
  private lastMotion = 0;
  private wasFixed = false;
  private readonly color = encoderColor();
  readonly still = new Stillness(Date.now(), navigator.maxTouchPoints === 0);
  private tilt: Tilt | null = null;
  private tilted = 0;
  sent = 0;
  private lostAt = 0;
  walk: Walk = { placed: 0, track: "starting" };
  tooDark = false;
  readonly ready = new Readiness();

  constructor(readonly joined: Joined) {}

  async connect(): Promise<void> {
    this.room.on(RoomEvent.DataReceived, (payload, participant, _kind, topic) =>
      this.received(payload, participant, topic),
    );
    await this.room.connect(this.joined.grant.url, this.joined.grant.token, {
      autoSubscribe: false,
    });
    const stream = this.canvas.captureStream(0);
    const [media] = stream.getVideoTracks();
    if (!media) throw Error("No canvas track");
    this.track = new LocalVideoTrack(media, undefined, true);
    await this.room.localParticipant.publishTrack(this.track, {
      name: "video",
      source: Track.Source.Camera,
      simulcast: false,
      videoCodec: "vp8",
      videoEncoding: { maxBitrate: 5_000_000, maxFramerate: 30 },
      degradationPreference: "maintain-resolution",
    });
    this.budget();
    this.budgetTimer = window.setInterval(() => this.budget(), 5000);
  }

  /** Ask for positions worked out from the video, because this device has none. */
  wantEstimates() {
    this.ready.want();
    this.budget();
  }

  /** Resolves when a scan may start. A camera left standing needs nobody to follow it. */
  async whenReady(signal: AbortSignal): Promise<void> {
    if (!this.still.fixed(Date.now())) await this.ready.wait(signal);
  }

  setLevel(level: Level) {
    this.dial.base = level;
    this.budget();
  }

  /** Draw one frame, announce it and hand it to the encoder. */
  push(source: CanvasImageSource, width: number, height: number, geometry: Geometry = {}) {
    if (!this.track) return;
    const idle = this.level === "Idle";
    if (idle) {
      const now = performance.now();
      if (now - this.lastIdle < 1000) return;
      this.lastIdle = now;
    }
    const [w, h] = frameSize(width, height, idle ? 640 : LONG_SIDE);
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
      this.small.width = PRINT_WIDTH;
      this.small.height = Math.max(18, Math.round((PRINT_WIDTH * h) / w));
    }
    const ctx = this.canvas.getContext("2d");
    const tiny = this.small.getContext("2d", { willReadFrequently: true });
    if (!ctx || !tiny) return;
    ctx.drawImage(source, 0, 0, w, h);
    tiny.drawImage(this.canvas, 0, 0, this.small.width, this.small.height);
    const pixels = tiny.getImageData(0, 0, this.small.width, this.small.height);
    if (this.sent % FPS === 0) this.tooDark = brightness(pixels.data) < DARK;
    const ms = Date.now();
    const notice = {
      ms,
      k: geometry.k ?? lens(w, h),
      print: printBase64(lumaPrint(pixels.data, pixels.width, pixels.height, this.color)),
      color: this.color,
      // Drawn as seen. Without this a receiver asks gravity, from a pose we may not have.
      rotation: 0,
    };
    if (geometry.pose)
      this.publish(encode({ kind: "pose", ms, values: geometry.pose }), "pose", false);
    if (geometry.depth && this.level === "Scan")
      this.publish(
        encode({
          kind: "depth",
          ms,
          width: geometry.depth.width,
          height: geometry.depth.height,
          indices: Array.from(geometry.depth.mm),
        }),
        "depth",
        true,
      );
    this.publish(encoder.encode(JSON.stringify(notice)), "frame", false);
    (this.track.mediaStreamTrack as CanvasCaptureMediaStreamTrack).requestFrame?.();
    this.sent++;
  }

  /** Which way the phone is held: what the gravity reading is checked against. */
  orient(event: Tilt) {
    this.tilt = { alpha: event.alpha, beta: event.beta, gamma: event.gamma };
    this.tilted = Date.now();
  }

  /** Going back to something seen would help the live 3D right now. */
  get goBack() {
    return this.walk.track === "lost" && Date.now() - this.lostAt < LOST_MS;
  }

  /** Take the camera off the place's screens. The room stays, for what it still has to place. */
  async hide() {
    const track = this.track;
    this.track = undefined;
    if (track) await this.room.localParticipant.unpublishTrack(track).catch(() => undefined);
  }

  /** Gravity and turn rate, for the vision worker's up direction and scale check. */
  motion(event: DeviceMotionEvent) {
    const now = Date.now();
    if (now - this.lastMotion < 100) return;
    const g = event.accelerationIncludingGravity,
      r = event.rotationRate;
    if (g?.x == null || g.y == null || g.z == null) return;
    this.lastMotion = now;
    this.still.observe(now, [g.x, g.y, g.z], r ? [r.alpha ?? 0, r.beta ?? 0, r.gamma ?? 0] : null);
    if (this.still.fixed(now) !== this.wasFixed) this.budget();
    const body = {
      ms: now,
      g: upright([g.x, g.y, g.z], now - this.tilted < TILT_MS ? this.tilt : null),
      r: r ? [r.alpha ?? 0, r.beta ?? 0, r.gamma ?? 0] : null,
      // iPhones before iOS 16.4 have only the older name, with -90 for 270.
      screen:
        ((screen.orientation?.angle ?? (window as { orientation?: number }).orientation ?? 0) +
          360) %
        360,
    };
    this.publish(encoder.encode(JSON.stringify(body)), "motion", false);
  }

  async close() {
    window.clearInterval(this.budgetTimer);
    await this.room.disconnect();
    this.track?.stop();
  }

  private budget() {
    if (this.room.state !== ConnectionState.Connected) return;
    // A camera left still is a fixed camera to the place (placed once, then watched).
    this.wasFixed = this.still.fixed(Date.now());
    const body = {
      level: this.level,
      pin: null,
      simulated: false,
      fixed: this.wasFixed,
      estimate: this.ready.asking(this.level === "Scan"),
    };
    this.publish(encoder.encode(JSON.stringify(body)), "budget", true);
  }

  private received(payload: Uint8Array, participant?: RemoteParticipant, topic?: string) {
    if (!participant) return;
    if (topic === "vision" && participant.identity === "worker:vision") {
      try {
        const said = JSON.parse(decoder.decode(payload)) as Partial<Walk> & { ready: unknown };
        this.ready.answer(said.ready);
        if (typeof said.placed === "number" && (said.track === "good" || said.track === "lost")) {
          if (said.track === "lost" && this.walk.track !== "lost") this.lostAt = Date.now();
          this.walk = { placed: said.placed, track: said.track };
        }
      } catch {
        // Not an answer this sensor understands.
      }
      return;
    }
    if (topic === "boost" && participant.identity.startsWith("worker:")) {
      try {
        const { sensorId, ms } = JSON.parse(decoder.decode(payload)) as {
          sensorId: unknown;
          ms: unknown;
        };
        if (sensorId === this.joined.sensorId && typeof ms === "number") {
          this.dial.boost(performance.now(), ms);
          this.budget();
        }
      } catch {
        // Ignore malformed room controls.
      }
      return;
    }
    if (topic !== "ping") return;
    try {
      const { sent } = JSON.parse(decoder.decode(payload)) as { sent: unknown };
      if (typeof sent !== "number") return;
      const body = encoder.encode(JSON.stringify({ sent, remote: Date.now() }));
      void this.room.localParticipant.publishData(body, {
        topic: "pong",
        reliable: false,
        destinationIdentities: [participant.identity],
      });
    } catch {
      // Not a ping this sensor understands.
    }
  }

  private publish(body: Uint8Array, topic: string, reliable: boolean) {
    if (this.room.state !== ConnectionState.Connected) return;
    void this.room.localParticipant
      .publishData(body as Uint8Array<ArrayBuffer>, { topic, reliable })
      .catch(() => undefined);
  }
}
