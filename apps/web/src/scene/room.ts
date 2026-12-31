import { Room, RoomEvent, Track, type RemoteParticipant, type RemoteTrack } from "livekit-client";
import type { components } from "@twin/contracts";
import { decode, offset, presets, type Level } from "@twin/live";
import { DrawPoll } from "./draw/poll";
import { placed } from "./layers/liveLens";
import { browserCamera, SceneError, sceneBase, sceneHeaders, wakeLive, type Failure } from "./api";
import { FUSED } from "./layers/mesh";
import { memory, type Delta, type Snapshot } from "./store";
import { inOrder } from "./deltas";
import { stage } from "./stage";
import { previewCache } from "./previews";
import { upright, type Rotation } from "./orientation";
import { expandRoster, isCamera, isVideoSource, receiving } from "./devices";
import { trash } from "./trash";
import { meshBundle, isManifest, LOD_FALLBACK_MS, type LodManifest } from "./lod";
import { takeLod } from "./prefetch";
import { bundled } from "./chunks";
import { past, snapshotAt, type History } from "./past";

export interface Sensor {
  kind?: string;
  bridge?: boolean;
  fixed?: boolean;
  lastFrame?: number;
  lastDecoded?: number;
  framesDecoded?: number;
  captureMs?: number;
  lastSeen?: number;
  fresh?: boolean;
  replayable?: boolean;
  calibration?: components["schemas"]["CalibrationRead"] | null;
  id: string;
  name: string;
  simulated: boolean;
  level?: Level;
  pin?: Level | null;
  track?: RemoteTrack;
  videoBytes: number;
  dataBytes: number;
  rate: number;
  color: number;
  offset: number;
  rtt: number;
  depth: number;
  /** Clockwise turn that makes this phone's video upright. */
  rotation: Rotation;
  /** Proposed server field: one physical device across scans and retries. */
  deviceId?: string | null;
}
interface Stats {
  timestamp: number;
  bytesReceived: number;
  framesDecoded?: number;
  type: string;
  kind: string;
}

// Waits of 1, 2, 4 … 32 s: about a minute in all.
const JOIN_RETRY_MAX_MS = 32_000;
const BROWSER_OFFER_MS = 60_000;
/** A phone's own mesh counts again once the server has sent no fused surface for this long. */
const FUSED_MS = 20_000;
const encoder = new TextEncoder(),
  decoder = new TextDecoder();
export function join(
  host: HTMLDivElement,
  initial: Snapshot,
  update: (name: string, sensors: Sensor[], status: string, scene: Snapshot["scene"]) => void,
  onFailure: (failure: Failure) => void,
) {
  void wakeLive();
  const base = sceneBase(initial.scene.id);
  let scene = initial.scene;
  const state = memory();
  const abort = new AbortController();
  const prepared = takeLod(initial.scene.id);
  async function bytes(path: string, signal: AbortSignal) {
    // Shape and Photo start together. Both await the same bytes, then drop
    // the extra reference instead of keeping a second mesh in memory.
    if (prepared?.coarse?.path === path) {
      const data = await prepared.coarse.data;
      delete prepared.coarse;
      signal.throwIfAborted();
      if (data) return data;
    }
    const response = await fetch(base + path, { signal, headers: sceneHeaders() });
    if (!response.ok) throw Error("Preview unavailable");
    return response.arrayBuffer();
  }
  const preview = previewCache((version, signal, max) =>
    bytes("/previews/" + String(version) + (max ? "?max=" + String(max) : ""), signal),
  );
  const chunk = previewCache(
    bundled(
      async (versions) => {
        const query = new URLSearchParams(versions.map((v) => ["versions", String(v)]));
        const response = await fetch(base + "/chunks?" + query.toString(), {
          signal: abort.signal,
          headers: sceneHeaders(),
        });
        // A server from before bundles: read the chunks one by one. Its gate refuses a route it
        // does not know (401, 403) before anything can answer 404.
        if ([401, 403, 404, 405].includes(response.status)) return null;
        if (!response.ok) throw new SceneError(response.status);
        return response.arrayBuffer();
      },
      (version, signal) => bytes("/previews/" + String(version), signal),
    ),
  );
  // One budget for the manifest and the coarse level together.
  const lodDeadline = Date.now() + LOD_FALLBACK_MS;
  const room = new Room();
  const drawPoll = new DrawPoll();
  let name = "Scene",
    status = "Connecting",
    closed = false;
  const sensors = new Map<string, Sensor>();
  let browserAllowed = false;
  let browserIds = new Set<string>();
  let browserCheck: AbortController | undefined;
  let nextBrowserCheck = 0;
  const view = stage(host, state, preview, api, {
    lod: manifest(),
    bytes,
    chunk,
    lodDeadline,
    cameraSource(id) {
      const s = sensors.get(id);
      return status === "Online" && s && placed(s, browserAllowed) ? s : undefined;
    },
  });
  // When the server last sent a sensor's fused surface, and the batches the phone sent before.
  const fused = new Map<string, number>();
  const early = new Map<string, Set<number>>();
  function ownMesh(id: string, now: number) {
    const last = fused.get(id);
    if (last === undefined) return true;
    if (now - last < FUSED_MS) return false;
    fused.delete(id);
    view.surfaces.fuse(id, false);
    return true;
  }
  function keepEarly(id: string, anchor: number) {
    const known = early.get(id) ?? new Set();
    early.set(id, known.add(anchor));
  }
  /** One block of the surface the server fuses from a sensor's depth: `shape.v1`. */
  function shape(bytes: Uint8Array, received: number) {
    const id = decoder.decode(bytes.subarray(1, 1 + (bytes[0] ?? 0)));
    if (!id || !admitted.has(id) || retired.has(id)) return;
    const p = decode(bytes.slice(1 + (bytes[0] ?? 0)));
    if (!("anchor" in p) || p.anchor < FUSED) return;
    if ("values" in p && !p.values.every(Number.isFinite)) return;
    fused.set(id, received);
    view.surfaces.fuse(id, true);
    const s = sensor(id);
    view.packet(id, p, s.color, received, s.rotation);
    // Its own batches are the same room in another cut.
    for (const anchor of early.get(id) ?? [])
      view.packet(id, { kind: "remove", ms: p.ms, anchor }, s.color, received);
    early.delete(id);
  }
  // Discovery may precede the roster. Suppress only previously admitted
  // publishers whose identity has been retired by a place correction.
  let admitted = new Set<string>();
  const retired = new Set<string>();
  // Remember settled sessions too. Roster polls and a resumed connection must
  // not restart a marker unless the publisher actually rejoined.
  const joined = new Map<string, { sid: string; confirmed: boolean }>();
  const previous = new Map<string, { time: number; bytes: number }>();
  async function api<T>(
    path: string,
    body?: object,
    signal = abort.signal,
    method = body ? "POST" : "GET",
  ): Promise<T> {
    const result = await fetch(base + path, {
      signal,
      method,
      body: body ? JSON.stringify(body) : undefined,
      headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
        ...sceneHeaders(),
      },
    });
    if (!result.ok) {
      if (!closed && !signal.aborted) {
        if (result.status === 401 || result.status === 403) onFailure("token");
        if (result.status === 404 && ["", "/snapshot", "/token"].includes(path))
          onFailure("missing");
      }
      throw new SceneError(result.status);
    }
    return (await result.json()) as T;
  }
  /** Proposed coarse-first manifest. Never hold the first draw for long on it. */
  async function manifest(): Promise<LodManifest | null> {
    // Usually read already, beside the snapshot; still never past the deadline.
    if (prepared) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const late = new Promise<null>((resolve) => {
        timer = setTimeout(() => resolve(null), Math.max(0, lodDeadline - Date.now()));
      });
      const data = await Promise.race([prepared.promise, late]);
      clearTimeout(timer);
      return isManifest(data) ? data : null;
    }
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), Math.max(0, lodDeadline - Date.now()));
    abort.signal.addEventListener("abort", () => request.abort(), { once: true });
    try {
      const response = await fetch(base + "/lod", {
        signal: request.signal,
        cache: "no-store",
        headers: sceneHeaders(),
      });
      if (!response.ok) return null;
      const data: unknown = await response.json();
      return isManifest(data) ? data : null;
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }
  function notify() {
    drawPoll.setOnline(status === "Online");
    if (!closed) view.refreshProjection();
    if (!closed)
      update(
        name,
        Array.from(sensors.values(), (s) => ({
          ...s,
          fresh: status === "Online" && receiving(s, Date.now()),
        })).sort((a, b) => a.name.localeCompare(b.name)),
        status,
        scene,
      );
  }
  function sensor(id: string) {
    let s = sensors.get(id);
    if (!s) {
      s = {
        id,
        name: "Camera",
        simulated: false,
        videoBytes: 0,
        dataBytes: 0,
        rate: 0,
        color: 0xffb400,
        offset: 0,
        rtt: Infinity,
        depth: 0,
        rotation: 0,
      };
      sensors.set(id, s);
    }
    return s;
  }
  // Old snapshots and later roster polls can outlive a rollout. Keep such
  // keyframes out of the layer store before it can request their previews.
  function visibleSnapshot(data: Snapshot) {
    if (initial.droneScans === true && data.droneScans === true) return data;
    const hidden = new Set(data.sensors.filter((s) => s.kind === "drone").map((s) => s.id));
    if (!hidden.size && !data.elements.some((e) => e.drone)) return data;
    return {
      ...data,
      sensors: data.sensors.filter((s) => !hidden.has(s.id)),
      scans: data.scans?.filter((s) => !s.sensorId || !hidden.has(s.sensorId)),
      elements: data.elements.filter((e) => !e.drone),
    };
  }
  /** Replace local memory even if the revision did not advance (a delete or restore). */
  async function reload() {
    const data = visibleSnapshot(await api<Snapshot>("/snapshot"));
    if (closed) return;
    generation++;
    history.clear();
    scene = data.scene;
    name = data.scene.name;
    state.store.setState({ version: -1 });
    state.load(data);
    view.surfaces.place(data.scans ?? []);
    updateSensors(data.sensors);
  }
  async function snapshot() {
    load(await api<Snapshot>("/snapshot"));
  }
  function load(data: Snapshot) {
    if (closed || data.scene.version < scene.version) return;
    data = visibleSnapshot(data);
    scene = data.scene;
    name = data.scene.name;
    state.load(data);
    view.surfaces.place(data.scans ?? []);
    updateSensors(data.sensors);
  }
  const deltas = inOrder<Delta>(
    (d) => {
      const applied = state.apply(d);
      // The scans' own poses and groups are not in the delta, and decide which are drawn.
      if (applied && d.op === "event" && d.event.kind === "scene-placed")
        void snapshot().catch(() => undefined);
      return applied;
    },
    () => state.store.getState().version,
    () => {
      // Perhaps a correction to an instant already read.
      history.clear();
      void snapshot().catch(() => undefined);
    },
  );
  // Share the place offer across roster polls, including denials. A new
  // publisher set must wait for its own decision, even if a request is in flight.
  function refreshBrowserOffer(list: Snapshot["sensors"]) {
    const browsers = list.filter((s) => s.kind === "browser");
    const ids = new Set(browsers.map((s) => s.id));
    if (ids.size !== browserIds.size || browsers.some((s) => !browserIds.has(s.id))) {
      browserCheck?.abort();
      browserCheck = undefined;
      browserIds = ids;
      browserAllowed = false;
      nextBrowserCheck = 0;
    }
    const now = Date.now();
    if (now < nextBrowserCheck || !browsers.some((s) => s.calibration)) return;
    nextBrowserCheck = now + BROWSER_OFFER_MS;
    browserCheck?.abort();
    const check = new AbortController();
    browserCheck = check;
    void browserCamera(scene.id, check.signal).then((offer) => {
      if (check.signal.aborted) return;
      browserCheck = undefined;
      browserAllowed = typeof offer?.test === "boolean";
      view.refreshProjection();
    });
  }
  function updateSensors(list: Snapshot["sensors"]) {
    if (initial.droneScans !== true) list = list.filter((s) => s.kind !== "drone");
    list = expandRoster(list);
    const current = new Set(list.map((info) => info.id));
    for (const id of sensors.keys()) {
      if (current.has(id)) continue;
      if (admitted.has(id)) retired.add(id);
      if (retired.has(id) || !room.remoteParticipants.has("sensor:" + id)) {
        joined.delete(id);
        pending.delete(id);
        previous.delete(id);
        view.leave(id);
        sensors.delete(id);
      }
    }
    admitted = current;
    refreshBrowserOffer(list);
    for (const info of list) {
      retired.delete(info.id);
      const item = sensor(info.id);
      item.kind = info.kind;
      item.name = info.name;
      item.bridge = info.bridge;
      item.replayable = !info.bridge;
      item.simulated = info.simulated ?? false;
      item.color = info.kind === "phone" ? 0xffb400 : 0xffffff;
      item.deviceId = (info as { deviceId?: string | null }).deviceId ?? null;
      const changed = item.calibration?.version !== info.calibration?.version;
      item.calibration = info.calibration;
      if (info.calibration?.registration === "drift" || info.calibration?.registration === "lost") {
        if (changed) view.leave(item.id);
        continue;
      }
      if (
        changed &&
        info.calibration &&
        (isCamera(info.kind) || !room.remoteParticipants.has("sensor:" + info.id))
      ) {
        view.packet(
          info.id,
          {
            kind: "pose",
            ms: Date.parse(info.calibration.createdAt),
            values: info.calibration.pose,
          },
          item.color,
          Date.now(),
        );
      }
    }
    for (const person of room.remoteParticipants.values()) admit(person);
    notify();
  }
  const history = past(async (t) => {
    const query = new URLSearchParams({ at: new Date(t).toISOString() });
    // Not through `api`: an older server's gate refuses this route (403) to a viewer it knows.
    // `seek` then asks for a snapshot, which does report a sign-in that has really ended.
    const response = await fetch(base + "/history?" + query.toString(), {
      signal: abort.signal,
      headers: sceneHeaders(),
    });
    if (!response.ok) throw new SceneError(response.status);
    const data = (await response.json()) as History;
    if (initial.droneScans !== true) {
      data.elements = data.elements.filter((e) => !e.drone);
      data.sensors = data.sensors.filter((s) => s.kind !== "drone");
    }
    return data;
  });
  function showPast(t: number, data: History) {
    const review = snapshotAt(data, t, scene, state.store.getState());
    state.store.setState({ review });
    view.seek(t, review.sensors);
  }
  let pendingSeek: AbortController | undefined;
  /** Show the place at `t`, or as it is now. Inside history already read, at once. */
  async function seek(t: number | null) {
    pendingSeek?.abort();
    if (t === null) {
      state.store.setState({ review: null });
      view.seek(null);
      return;
    }
    const known = history.find(t);
    if (known) {
      showPast(t, known);
      history.ahead(t);
      return;
    }
    const request = new AbortController();
    pendingSeek = request;
    try {
      const data = await history.load(t);
      if (!request.signal.aborted && !closed) showPast(t, data);
    } catch {
      // A server from before `/history`, or a failed read: this one instant by itself.
      const query = new URLSearchParams({ at: new Date(t).toISOString() });
      const review = request.signal.aborted
        ? null
        : await api<Snapshot>("/snapshot?" + query.toString(), undefined, request.signal)
            .then(visibleSnapshot)
            .catch(() => null);
      if (request.signal.aborted || closed) return;
      state.store.setState({ review });
      view.seek(t, review?.sensors);
    }
  }
  function signal(topic: string, payload: object, destination?: string) {
    return room.localParticipant
      .publishData(encoder.encode(JSON.stringify(payload)), {
        topic,
        reliable: topic !== "ping",
        destinationIdentities: destination ? [destination] : undefined,
      })
      .catch((error: unknown) => {
        // Reload can close the data channel between the Online check and
        // publish. Pings repeat and pins stay pending for the next tick.
        if (error instanceof Error && error.name === "UnexpectedConnectionState") return;
        throw error;
      });
  }
  // The first packets can precede participant discovery at a publisher.
  // Retry until the publisher echoes the requested state or a newer pin replaces it.
  const pending = new Map<string, { level: Level | null; expires: number }>();
  function pin(id: string, level: Level | null) {
    pending.set(id, { level, expires: Date.now() + 10000 });
    return signal("pin", { sensorId: id, level }, "sensor:" + id);
  }
  let ticks = 0;
  room.on(RoomEvent.TrackSubscribed, (track, _, person) => {
    if (!closed && person.identity.startsWith("sensor:") && track.kind === Track.Kind.Video) {
      if (retired.has(person.identity.slice(7))) return;
      admit(person);
      const s = sensor(person.identity.slice(7));
      s.track = track;
      s.framesDecoded = s.lastDecoded = s.captureMs = s.lastFrame = undefined;
      s.rtt = Infinity;
      s.offset = 0;
      s.lastSeen = Date.now();
      previous.delete(s.id);
      notify();
    }
  });
  room.on(RoomEvent.TrackUnsubscribed, (track, _, person) => {
    track.detach();
    const s = sensors.get(person.identity.slice(7));
    if (!closed && s?.track === track) {
      view.video(s.id, undefined);
      s.lastFrame = undefined;
      s.track = undefined;
      s.rate = 0;
      notify();
    }
  });
  room.on(RoomEvent.ParticipantDisconnected, (person) => {
    if (!closed && person.identity.startsWith("preview:")) {
      // The phone switches identities after /match commits. Only the API
      // can move the local group. A dropped provisional session has no pose.
      void snapshot()
        .catch(() => undefined)
        .finally(() => view.surfaces.disconnected(person.identity, person.sid));
      return;
    }
    if (closed || !person.identity.startsWith("sensor:")) return;
    const id = person.identity.slice(7);
    const current = room.remoteParticipants.get(person.identity);
    if (current && current.sid !== person.sid) return;
    leave(id);
  });
  function leave(id: string) {
    joined.delete(id);
    view.leave(id);
    const s = sensors.get(id);
    if (s) {
      s.level = undefined;
      s.fixed = undefined;
      s.lastFrame = undefined;
      s.track = undefined;
      s.rate = 0;
      notify();
    }
  }
  function admit(person: RemoteParticipant) {
    if (closed || !person.identity.startsWith("sensor:")) return;
    const id = person.identity.slice(7);
    const previous = joined.get(id);
    const s = sensors.get(id);
    const registration = s?.calibration?.registration;
    if (
      retired.has(id) ||
      person.attributes?.bridge ||
      s?.bridge ||
      (s?.kind && s.kind !== "phone") ||
      registration === "drift" ||
      registration === "lost"
    ) {
      if (previous) {
        joined.delete(id);
        view.cancelWake(id);
      }
      return;
    }
    // Discovery can beat the roster. Record the baseline and early poses now,
    // but only show them once the roster confirms this is a phone.
    const confirmed = s?.kind === "phone";
    if (previous?.confirmed === confirmed && previous.sid === person.sid) return;
    if (previous && previous.sid !== person.sid) leave(id);
    joined.set(id, { sid: person.sid, confirmed });
    view.join(id, confirmed);
  }
  function reconcile() {
    for (const id of joined.keys()) {
      if (!room.remoteParticipants.has("sensor:" + id)) leave(id);
    }
    for (const person of room.remoteParticipants.values()) admit(person);
  }
  room.on(RoomEvent.ParticipantConnected, (person) => {
    ticks = 0; // Whoever joined may be starting a scan.
    if (closed) return;
    admit(person);
    void snapshot().catch(() => undefined);
  });
  room.on(RoomEvent.DataReceived, (bytes, person, _, topic) => {
    const received = Date.now();
    if (closed || !topic) return;
    try {
      if (topic === "draw-settled") {
        if (
          person?.identity.startsWith("worker:") &&
          bytes.length === 2 &&
          decoder.decode(bytes) === "{}"
        )
          drawPoll.settled();
        return;
      }
      if (topic === "state" && person?.identity.startsWith("worker:")) {
        deltas.receive(JSON.parse(decoder.decode(bytes)) as Delta);
        return;
      }
      if (!person) {
        // The server sends with no participant, but so does anyone who has just left. Take
        // only its photo notices: the picture itself is read from the API by version.
        if (topic !== "state") return;
        const d = JSON.parse(decoder.decode(bytes)) as Delta;
        if (d.op === "upsert" && /^kf:[^:]+:p\d{8}$/.test(d.element.id)) deltas.receive(d);
        return;
      }
      if (topic === "shape.v1") {
        if (person.identity.startsWith("worker:")) shape(bytes, received);
        return;
      }
      if (person.identity.startsWith("preview:")) {
        if (
          (topic === "depth" || topic === "surface.v1") &&
          !retired.has(person.identity.slice(8)) &&
          room.remoteParticipants.get(person.identity)?.sid === person.sid
        )
          void view.surfaces.receive(person.identity, person.sid, topic, bytes);
        return;
      }
      if (!person.identity.startsWith("sensor:")) return;
      if (retired.has(person.identity.slice(7))) return;
      const s = sensor(person.identity.slice(7));
      s.dataBytes += bytes.length;
      if (!isVideoSource(s.kind) && !s.bridge) s.lastSeen = received;
      if (topic === "frame") {
        const { ms } = JSON.parse(decoder.decode(bytes)) as { ms: number };
        if (!Number.isFinite(ms) || ms <= (s.captureMs ?? 0)) return;
        const stamp = ms - s.offset;
        if (stamp < received - 3500 || stamp > received + 500) return;
        s.captureMs = ms;
        s.lastFrame = Math.min(received, stamp);
      }
      if (
        !s.bridge &&
        !person.attributes?.bridge &&
        (!s.kind || s.kind === "phone") &&
        (topic === "still" || topic === "surface.v1" || topic === "depth") &&
        room.remoteParticipants.get(person.identity)?.sid === person.sid
      )
        void view.surfaces.receive(person.identity, person.sid, topic, bytes);
      if (topic === "mesh.preview.v1") {
        if (
          s.bridge ||
          person.attributes?.bridge ||
          bytes.length >= 15 * 1024 ||
          room.remoteParticipants.get(person.identity)?.sid !== person.sid
        )
          return;
        if (!ownMesh(s.id, received)) return;
        const chunks = meshBundle(bytes.slice().buffer);
        if (chunks.length > 4) return;
        for (const chunk of chunks)
          if (
            chunk.kind === "add" &&
            chunk.indices.length &&
            chunk.indices.length <= 270 &&
            chunk.values.every(Number.isFinite)
          ) {
            keepEarly(s.id, chunk.anchor);
            view.previewMesh(s.id, chunk);
          }
        return;
      }
      if (topic === "pose" || topic === "mesh" || topic === "depth") {
        if (
          topic === "pose" &&
          (s.calibration?.registration === "drift" || s.calibration?.registration === "lost")
        )
          return;
        if (
          s.bridge ||
          (topic === "pose" &&
            (s.calibration?.method === "manual" || s.calibration?.method.startsWith("T2/")))
        )
          return;
        if (topic === "mesh" && !ownMesh(s.id, received)) return;
        const p = decode(bytes);
        if ("values" in p && !p.values.every(Number.isFinite)) return;
        if (p.kind === "depth") s.depth++;
        if (p.kind === "add" || p.kind === "update") keepEarly(s.id, p.anchor);
        if (p.kind === "pose" && s.color === 0xffb400) {
          const rotation = upright(p.values, s.rotation);
          if (rotation !== s.rotation) {
            s.rotation = rotation;
            notify();
          }
        }
        view.packet(s.id, p, s.color, received, s.rotation);
      } else if (topic === "budget") {
        const b = JSON.parse(decoder.decode(bytes)) as {
          level: Level;
          pin: Level | null;
          simulated: boolean;
          fixed?: boolean;
        };
        if (Object.hasOwn(presets, b.level)) {
          if (typeof b.fixed === "boolean") {
            if (!b.fixed && s.kind === "browser") view.leave(s.id);
            s.fixed = b.fixed;
          }
          s.level = b.level;
          s.pin = b.pin;
          if (pending.get(s.id)?.level === b.pin) pending.delete(s.id);
          s.simulated ||= b.simulated;
          notify();
        }
      } else if (topic === "pong") {
        const { remote, sent } = JSON.parse(decoder.decode(bytes)) as {
          remote: number;
          sent: number;
        };
        if (received - sent < s.rtt) {
          s.rtt = received - sent;
          s.offset = offset(sent, remote, received);
        }
      }
    } catch {
      /* Discard malformed or newer packets without interrupting media. */
    }
  });
  async function sample(s: Sensor) {
    const track = s.track;
    if (!track) return;
    const stats = await track.getRTCStatsReport();
    if (!stats || track !== s.track) return;
    let bytes = 0,
      decoded = 0;
    stats.forEach((r: Stats) => {
      if (r.type === "inbound-rtp" && r.kind === "video") {
        bytes += r.bytesReceived;
        decoded += r.framesDecoded ?? 0;
      }
    });
    const time = performance.now(),
      before = previous.get(s.id);
    if (decoded > (s.framesDecoded ?? 0)) {
      s.lastDecoded = Date.now();
      if (receiving(s, s.lastDecoded)) s.lastSeen = s.lastDecoded;
    }
    s.framesDecoded = decoded;
    if (!isVideoSource(s.kind) && !s.bridge && bytes > s.videoBytes) s.lastSeen = Date.now();
    s.videoBytes = bytes;
    const total = bytes + s.dataBytes;
    if (before && time > before.time)
      s.rate = Math.max(0, ((total - before.bytes) * 8) / (time - before.time) / 1000);
    previous.set(s.id, { time, bytes: total });
  }
  async function stats() {
    await Promise.all(Array.from(sensors.values(), sample));
    return Array.from(sensors.values(), (s) => ({
      id: s.id,
      name: s.name,
      level: s.level,
      video: s.videoBytes,
      data: s.dataBytes,
      depth: s.depth,
    }));
  }
  // Stop, Build and sensor calibration can commit without a room packet.
  let polling = false;
  let generation = 0;
  const refresh = setInterval(async () => {
    // A page nobody looks at catches up on the first tick after it shows again.
    if (polling || closed || document.hidden) return;
    // A place at rest needs a third of the reads. A scan, and the build right after it, need all.
    const busy =
      !!scene.scanId &&
      (!scene.stoppedAt || Date.now() - Date.parse(scene.stoppedAt) < 30 * 60_000);
    if (!busy && ticks++ % 3) return;
    polling = true;
    const before = generation;
    try {
      const [head, list] = await Promise.all([
        api<Snapshot["scene"]>(""),
        api<Snapshot["sensors"]>("/sensors"),
      ]);
      if (!closed && generation === before) {
        if (head.visitCount !== scene.visitCount) {
          await reload();
          return;
        }
        const changed = head.scanId !== scene.scanId || head.stoppedAt !== scene.stoppedAt;
        scene = head;
        updateSensors(list);
        if (changed || head.version > state.store.getState().version) await snapshot();
      }
    } catch {
      /* Retry on the next tick. */
    } finally {
      polling = false;
    }
  }, 2000);
  const timer = setInterval(() => {
    if (status === "Online") {
      for (const [id, request] of pending) {
        if (Date.now() > request.expires) pending.delete(id);
        else void signal("pin", { sensorId: id, level: request.level }, "sensor:" + id);
      }
      notify();
      void stats()
        .then(notify)
        .catch(() => undefined);
      void signal("ping", { sent: Date.now() });
    }
  }, 1000);
  room.on(RoomEvent.Disconnected, () => {
    if (closed) return;
    for (const id of joined.keys()) leave(id);
    view.surfaces.reset();
    status = "Offline";
    pendingSeek?.abort();
    notify();
  });
  room.on(RoomEvent.Reconnecting, () => {
    view.surfaces.reset();
    status = "Connecting";
    pendingSeek?.abort();
    notify();
  });
  room.on(RoomEvent.Reconnected, () => {
    if (closed) return;
    reconcile();
    status = "Online";
    drawPoll.setOnline(true);
    void snapshot().catch(() => undefined);
  });
  async function connect() {
    load(initial);
    const grant = await api<components["schemas"]["Grant"]>("/token", { role: "viewer" });
    if (closed) return;
    await room.connect(grant.url, grant.token);
    if (closed) {
      await room.disconnect();
      return;
    }
    status = "Online";
    reconcile();
    notify();
    await catchUp();
  }
  /**
   * The view opened on a snapshot read moments ago (or on hover, in the list). Joining reads
   * only the place's head, and the whole snapshot again only if something committed since:
   * no second copy of every element on each open.
   */
  async function catchUp() {
    // The head and the roster, as the 2 s poll reads them: a phone registered since counts too.
    const [head, list] = await Promise.all([
      api<Snapshot["scene"]>(""),
      api<Snapshot["sensors"]>("/sensors"),
    ]);
    if (closed) return;
    if (head.visitCount !== scene.visitCount) return reload();
    const changed = head.scanId !== scene.scanId || head.stoppedAt !== scene.stoppedAt;
    if (changed || head.version > state.store.getState().version) await snapshot();
    else updateSensors(list);
  }
  // A room stopped while idle takes a few seconds to start, so keep trying for about a minute.
  let retry: ReturnType<typeof setTimeout> | undefined;
  async function connectWithRetry() {
    for (let wait = 1000; ; wait *= 2) {
      try {
        return await connect();
      } catch (error) {
        if (closed || wait > JOIN_RETRY_MAX_MS) throw error;
        await new Promise<void>((resolve) => {
          retry = setTimeout(resolve, wait);
        });
        if (closed) return;
      }
    }
  }
  void connectWithRetry().catch(() => {
    view.surfaces.reset();
    status = "Offline";
    pendingSeek?.abort();
    notify();
  });
  return {
    view,
    seek,
    async instant(t: number, signal: AbortSignal) {
      try {
        const data = await history.load(t);
        return { t, snapshot: snapshotAt(data, t, scene, state.store.getState()) };
      } catch {
        const query = new URLSearchParams({ at: new Date(t).toISOString() });
        return {
          t,
          snapshot: visibleSnapshot(
            await api<Snapshot>("/snapshot?" + query.toString(), undefined, signal),
          ),
        };
      }
    },
    /** Read the history around `t` before it is asked for: a hand is on its way to the track. */
    prepare(t: number) {
      if (!history.find(t)) void history.load(t).catch(() => undefined);
    },
    /** One photo's bytes; `max` asks for a smaller copy (longest edge, px). */
    photo: (version: number, signal: AbortSignal, max: number) => preview(version, signal, max),
    state,
    stats,
    pin,
    drawPoll,
    drawPresence: (open: boolean) => {
      if (!closed && status === "Online")
        void signal(open ? "draw-open" : "draw-close", {}).catch(() => undefined);
    },
    wakeDraw: () => {
      // Best effort. The worker also checks the queue every four seconds.
      if (!closed && status === "Online") void signal("draw-ready", {}).catch(() => undefined);
    },
    async placeCamera(sensor: Sensor, pose: number[]) {
      const prior = sensor.calibration;
      const body: components["schemas"]["CalibrationCreate"] = {
        pose,
        method: "manual",
        registration: "registered",
        quality: 0,
        intrinsics: prior?.intrinsics ?? [320, 320, 319.5, 179.5],
        resolution: prior?.resolution ?? [640, 360],
        distortion: prior?.distortion ?? null,
      };
      await api(
        "/sensors/" +
          encodeURIComponent(sensor.id) +
          "/calibration?expectedVersion=" +
          String(prior?.version ?? 0),
        body,
        abort.signal,
        "PUT",
      );
      generation++;
      await catchUp();
    },
    async move(scanId: string, sceneId: string) {
      await api("/scans/" + encodeURIComponent(scanId) + "/move", { sceneId });
      generation++;
      history.clear();
      await snapshot();
      notify();
    },
    /** Soft-delete one scan, then redraw from the server's head. */
    async deleteScan(scanId: string) {
      await trash.scan(initial.scene.id, scanId);
      await reload();
    },
    async restoreScan(scanId: string) {
      await trash.restoreScan(initial.scene.id, scanId);
      await reload();
    },
    async setImprovement(keepImproving: boolean) {
      const patch: components["schemas"]["PlaceUpdate"] = { keepImproving };
      const updated = await api<Snapshot["scene"]>("", patch, abort.signal, "PATCH");
      scene = { ...scene, keepImproving: updated.keepImproving };
      generation++;
      notify();
    },
    async build(choice: components["schemas"]["ScanBuild"]) {
      scene = await api<Snapshot["scene"]>("/build", { ...choice, scanId: scene.scanId });
      generation++;
      notify();
    },
    dispose() {
      clearTimeout(retry);
      clearInterval(refresh);
      closed = true;
      browserCheck?.abort();
      pendingSeek?.abort();
      deltas.dispose();
      abort.abort();
      clearInterval(timer);
      void room.disconnect();
      view.dispose();
    },
  };
}
