/* eslint-disable @typescript-eslint/no-non-null-assertion -- pixel and grid loops stay in range */
import * as T from "three";
import { encode, type Packet } from "@twin/live";
import { memory, type Element, type Snapshot } from "../scene/store";
import { stage } from "../scene/stage";

/**
 * Replays a phone scan of a made-up room into the live 3D view and measures how steady the
 * picture is while it builds (e2e/scene-steady.spec.ts).
 *
 * The shape is sent the way the phone sends it (LiveLink `MeshSchedule`): each patch ARKit
 * keeps is cut into batches of 300 triangles by their order, batches go out one at a time, and
 * a revision puts its triangles in another order. A batch id then stands for another piece of
 * the wall until its neighbours arrive too: in a real scan on 2026-12-28, 107 of 858 revised
 * batches came back at less than half their size.
 *
 * Every picture is compared with the finished room drawn from the same place, so a change for
 * the better and a change for the worse can be told apart.
 */

const SIZE = { w: 640, h: 400 };
const ROOM = { x: 2.4, y: 2.5, z: 2.4 };
const BATCH = 300;
const SENSOR = "11111111-1111-4111-8111-111111111111";

/** A seeded generator, so every run sees the same scan. */
function seeded(seed: number) {
  let s = seed;
  return () => {
    s = (s * 1664525 + 1013904223) % 4294967296;
    return s / 4294967296;
  };
}

interface Face {
  origin: T.Vector3;
  u: T.Vector3;
  v: T.Vector3;
}
const vec = (x: number, y: number, z: number) => new T.Vector3(x, y, z);
/** Two walls, the floor and a cabinet: what the view from the open corner sees. */
const faces: Face[] = [
  { origin: vec(-ROOM.x, 0, -ROOM.z), u: vec(2 * ROOM.x, 0, 0), v: vec(0, ROOM.y, 0) },
  { origin: vec(-ROOM.x, 0, ROOM.z), u: vec(0, 0, -2 * ROOM.z), v: vec(0, ROOM.y, 0) },
  { origin: vec(-ROOM.x, 0, ROOM.z), u: vec(2 * ROOM.x, 0, 0), v: vec(0, 0, -2 * ROOM.z) },
  { origin: vec(-0.6, 0, -1.2), u: vec(1.2, 0, 0), v: vec(0, 0.9, 0) },
  { origin: vec(-0.6, 0.9, -1.2), u: vec(1.2, 0, 0), v: vec(0, 0, -0.6) },
  { origin: vec(0.6, 0, -1.2), u: vec(0, 0, -0.6), v: vec(0, 0.9, 0) },
];

/** The room's own colours: a pattern with edges, so blur and misplacement show. */
const paint = `
vec3 paint(vec3 p) {
  vec3 q = floor(p * 2.5 + 0.001);
  float c = mod(q.x + q.y + q.z, 2.0);
  vec3 a = 0.5 + 0.35 * cos(vec3(0.0, 2.0, 4.0) + p.x * 1.3 + p.y * 1.7 + p.z * 0.9);
  return mix(a, a * 0.55 + 0.1, c);
}`;
function truth() {
  const group = new T.Scene();
  const material = new T.ShaderMaterial({
    side: T.DoubleSide,
    uniforms: { gain: { value: 1 } },
    vertexShader: `varying vec3 w; void main() { w = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `varying vec3 w; uniform float gain; ${paint}
      void main() { gl_FragColor = vec4(paint(w) * gain, 1.0); }`,
  });
  for (const f of faces) {
    const g = new T.BufferGeometry();
    const p = [
      f.origin,
      f.origin.clone().add(f.u),
      f.origin.clone().add(f.u).add(f.v),
      f.origin.clone().add(f.v),
    ];
    g.setAttribute(
      "position",
      new T.Float32BufferAttribute(
        p.flatMap((x) => x.toArray()),
        3,
      ),
    );
    g.setIndex([0, 1, 2, 0, 2, 3]);
    group.add(new T.Mesh(g, material));
  }
  return { group, material };
}

/** Distance along a ray to the nearest face, or 0. */
function cast(eye: T.Vector3, ray: T.Vector3) {
  let best = Infinity;
  const n = new T.Vector3(),
    p = new T.Vector3();
  for (const f of faces) {
    n.crossVectors(f.u, f.v).normalize();
    const d = ray.dot(n);
    if (Math.abs(d) < 1e-6) continue;
    const t = p.subVectors(f.origin, eye).dot(n) / d;
    if (t < 0.05 || t > best) continue;
    p.copy(eye).addScaledVector(ray, t).sub(f.origin);
    const a = p.dot(f.u) / f.u.lengthSq(),
      b = p.dot(f.v) / f.v.lengthSq();
    if (a >= 0 && a <= 1 && b >= 0 && b <= 1) best = t;
  }
  return best < 8 ? best : 0;
}

/** Where the phone is and looks at time `t` (0..1) of the walk. */
function phoneAt(t: number) {
  const angle = -0.7 + 1.5 * t + 0.25 * Math.sin(t * 19);
  const eye = vec(1.2 - 1.3 * t, 1.4 + 0.25 * Math.sin(t * 11), 1.5 - 0.9 * Math.sin(t * Math.PI));
  const look = vec(Math.sin(-angle) * 2, 0.95 + 0.75 * Math.sin(t * 23), -2);
  const m = new T.Matrix4().lookAt(eye, look, vec(0, 1, 0));
  return { eye, turn: new T.Quaternion().setFromRotationMatrix(m) };
}

const K = [0.75, 1, 0.5, 0.5] as const;
function camera() {
  const c = new T.PerspectiveCamera(
    2 * T.MathUtils.radToDeg(Math.atan(0.5 / K[1])),
    4 / 3,
    0.02,
    50,
  );
  return c;
}

export interface Steadiness {
  frames: number;
  seconds: number;
  /** Share of the picture that showed surface and then showed none, summed over the scan. */
  lost: number;
  /** Share of the picture that got clearly worse from one look to the next, summed. */
  worse: number;
  /** The most that got worse in a single look. */
  worstLook: number;
  /** Share of the room on screen at the end, and its mean colour error (0..255). */
  covered: number;
  error: number;
  /** Mean colour error over the whole scan, bare screen counted as fully wrong. */
  meanError: number;
  /** Drawing sizes used: more than one means the whole picture went blurry and back. */
  ratios: number[];
  log: { t: number; lost: number; worse: number; covered: number }[];
}

export async function startSteadyHarness(host: HTMLDivElement, seconds = 24): Promise<Steadiness> {
  // The stage clears after presenting. Keep the picture so it can be read back.
  // eslint-disable-next-line @typescript-eslint/unbound-method -- called with its canvas below
  const get = HTMLCanvasElement.prototype.getContext as (
    this: HTMLCanvasElement,
    ...a: unknown[]
  ) => unknown;
  HTMLCanvasElement.prototype.getContext = function (
    this: HTMLCanvasElement,
    kind: string,
    o?: object,
  ) {
    return get.call(
      this,
      kind,
      kind.startsWith("webgl") ? { ...o, preserveDrawingBuffer: true } : o,
    );
  } as typeof HTMLCanvasElement.prototype.getContext;

  const random = seeded(7);
  const noise = (size: number) => (random() + random() + random() - 1.5) * size;
  const { group: room, material } = truth();

  // The phone's camera: photos and the matching depth.
  const shotCanvas = document.createElement("canvas");
  const shotGl = new T.WebGLRenderer({ canvas: shotCanvas, antialias: true });
  shotGl.outputColorSpace = T.LinearSRGBColorSpace;
  const lens = camera();
  async function photo(w: number, h: number, gain: number, eye: T.Vector3, turn: T.Quaternion) {
    shotGl.setSize(w, h, false);
    material.uniforms.gain!.value = gain;
    lens.position.copy(eye);
    lens.quaternion.copy(turn);
    shotGl.render(room, lens);
    const blob = await new Promise<Blob>((done) =>
      shotCanvas.toBlob((b) => done(b!), "image/jpeg", 0.9),
    );
    return new Uint8Array(await blob.arrayBuffer());
  }
  function depthOf(w: number, h: number, eye: T.Vector3, turn: T.Quaternion) {
    const out: number[] = [];
    const ray = new T.Vector3();
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        ray.set(((x + 0.5) / w - K[2]) / K[0], (K[3] - (y + 0.5) / h) / K[1], -1);
        const d = cast(eye, ray.applyQuaternion(turn));
        out.push(d ? Math.round(1000 * (d + noise(0.012 * d))) : 0);
      }
    return out;
  }

  // ---- the server's side of the scan
  const state = memory();
  const files = new Map<number, ArrayBuffer>();
  const small = new Map<number, ArrayBuffer>();
  const started = Date.now();
  const scan = {
    id: "22222222-2222-4222-8222-222222222222",
    sensorId: SENSOR,
    pose: [0, 0, 0, 0, 0, 0, 1],
    result: "new",
    placement: "locked",
    startedAt: new Date(started).toISOString(),
    stoppedAt: null,
  };
  state.load({
    scene: { id: "s", name: "Room", createdAt: new Date(started).toISOString(), version: 0 },
    scans: [scan],
    elements: [],
    events: [],
    sensors: [],
  } as unknown as Snapshot);
  const element = (id: string, layer: string, cls: string, pose: number[]): Element =>
    ({
      id,
      version: state.store.getState().version + 1,
      class: cls,
      layer,
      createdAt: new Date().toISOString(),
      supersededAt: null,
      pose,
      bounds: [],
      provenance: "observed",
      evidenceRefs: [SENSOR],
    }) as unknown as Element;
  const upsert = (e: Element) =>
    state.apply({ op: "upsert", version: e.version, ms: Date.now(), element: e });

  const read = (version: number, _signal: AbortSignal, max?: number) => {
    const data = (max ? small.get(version) : undefined) ?? files.get(version);
    return data
      ? new Promise<ArrayBuffer>((done) => setTimeout(() => done(data.slice(0)), 60))
      : Promise.reject(Error("missing"));
  };
  const view = stage(host, state, read, () => Promise.reject(Error("offline")), {
    lod: Promise.resolve({ version: 0, photoMax: 320, mesh: [] } as never),
  });
  view.surfaces.place([scan]);
  for (const name of ["Cameras", "Live", "Agent model", "Mesh"] as const) view.visible(name, false);
  const eye = [3.4, 2.9, 4.4],
    target = [-0.3, 0.9, -0.6];
  view.look(eye, target);

  // ---- the finished room from the same place
  const refGl = new T.WebGLRenderer({ antialias: false, preserveDrawingBuffer: true, alpha: true });
  refGl.outputColorSpace = T.LinearSRGBColorSpace;
  refGl.setSize(SIZE.w, SIZE.h, false);
  const refCam = new T.PerspectiveCamera(44, SIZE.w / SIZE.h, 0.025, 150);
  refCam.position.fromArray(eye);
  refCam.lookAt(vec(target[0]!, target[1]!, target[2]!));
  material.uniforms.gain!.value = 1;
  refGl.render(room, refCam);
  const W = SIZE.w / 2,
    H = SIZE.h / 2;
  const flat = document.createElement("canvas");
  flat.width = W;
  flat.height = H;
  const ctx = flat.getContext("2d", { willReadFrequently: true })!;
  const grab = (from: HTMLCanvasElement) => {
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(from, 0, 0, W, H);
    return ctx.getImageData(0, 0, W, H).data;
  };
  const reference = grab(refGl.domElement);
  const canvas = host.querySelector("canvas")!;
  const frame = () => new Promise((done) => requestAnimationFrame(done));
  const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
  for (let i = 0; i < 6; i++) await frame();
  await wait(400);
  const bare = grab(canvas);

  // ---- the phone's side: patches of surface, about a metre each
  interface Patch {
    points: T.Vector3[];
    cells: [number, number, number, number][];
    seen: Set<number>;
    drawnSeen: number;
    order: number;
    ids: number[];
  }
  const STEP = 0.05;
  const patches: Patch[] = [];
  for (const f of faces) {
    const lu = f.u.length(),
      lv = f.v.length();
    const pu = Math.max(1, Math.round(lu / 1.2)),
      pv = Math.max(1, Math.round(lv / 1.25));
    for (let a = 0; a < pu; a++)
      for (let b = 0; b < pv; b++) {
        const nu = Math.ceil(lu / pu / STEP),
          nv = Math.ceil(lv / pv / STEP);
        const points: T.Vector3[] = [];
        for (let j = 0; j <= nv; j++)
          for (let i = 0; i <= nu; i++)
            points.push(
              f.origin
                .clone()
                .addScaledVector(f.u, (a + i / nu) / pu)
                .addScaledVector(f.v, (b + j / nv) / pv),
            );
        const cells: Patch["cells"] = [];
        for (let j = 0; j < nv; j++)
          for (let i = 0; i < nu; i++) {
            const k = j * (nu + 1) + i;
            cells.push([k, k + 1, k + nu + 2, k + nu + 1]);
          }
        patches.push({ points, cells, seen: new Set(), drawnSeen: 0, order: 0, ids: [] });
      }
  }
  let serial = 0;
  const pending: (() => void)[] = [];
  const persisted: { at: number; run: () => void }[] = [];
  function revise(p: Patch) {
    p.drawnSeen = p.seen.size;
    // ARKit renumbers a patch it revises: the same triangles start elsewhere in the list.
    p.order = (p.order + 0.2 + 0.6 * random()) % 1;
    const seen = [...p.seen].sort((a, b) => a - b);
    const from = Math.floor(p.order * seen.length);
    const list = [...seen.slice(from), ...seen.slice(0, from)];
    const moved = p.points.map((q) => q.clone().add(vec(noise(0.012), noise(0.012), noise(0.012))));
    const batches = Math.ceil((2 * list.length) / BATCH);
    while (p.ids.length > batches) {
      const id = p.ids.pop()!;
      pending.push(() => {
        view.packet(SENSOR, { kind: "remove", anchor: id, ms: Date.now() }, 0, Date.now());
        persisted.push({
          at: Date.now() + 900,
          run: () =>
            state.apply({
              op: "remove",
              id: `mesh:${SENSOR}:${String(id)}`,
              version: state.store.getState().version + 1,
              ms: Date.now(),
            }),
        });
      });
    }
    while (p.ids.length < batches) p.ids.push(++serial);
    p.ids.forEach((id, n) => {
      const values: number[] = [],
        indices: number[] = [];
      for (const c of list.slice((n * BATCH) / 2, ((n + 1) * BATCH) / 2)) {
        const [i, j, k, l] = p.cells[c]!;
        for (const [x, y, z] of [
          [i, j, k],
          [i, k, l],
        ] as const)
          for (const q of [x, y, z]) {
            indices.push(values.length / 3);
            values.push(...moved[q]!.toArray());
          }
      }
      const packet = {
        kind: "add",
        anchor: id,
        color: 0,
        ms: Date.now(),
        values,
        indices,
      } as Packet;
      pending.push(() => {
        view.packet(SENSOR, packet, 0, Date.now());
        persisted.push({
          at: Date.now() + 900,
          run: () => {
            const e = element(
              `mesh:${SENSOR}:${String(id)}`,
              "mesh",
              "chunk",
              [0, 0, 0, 0, 0, 0, 1],
            );
            files.set(e.version, encode(packet).slice().buffer);
            upsert(e);
          },
        });
      });
    });
  }
  function look(at: ReturnType<typeof phoneAt>) {
    const inverse = at.turn.clone().invert();
    const c = new T.Vector3();
    for (const p of patches)
      p.cells.forEach(([a, , b], n) => {
        if (p.seen.has(n)) return;
        c.addVectors(p.points[a]!, p.points[b]!).multiplyScalar(0.5);
        const far = c.distanceTo(at.eye);
        const ray = c.clone().sub(at.eye).normalize();
        const hit = cast(at.eye, ray);
        c.sub(at.eye).applyQuaternion(inverse);
        const u = (K[0] * c.x) / -c.z,
          v = (K[1] * c.y) / -c.z;
        if (c.z < 0 && Math.abs(u) < 0.45 && Math.abs(v) < 0.45 && Math.abs(hit - far) < 0.05)
          p.seen.add(n);
      });
  }
  const tracked = (at: ReturnType<typeof phoneAt>) => {
    // Tracking is good to about a centimetre and a third of a degree.
    const p = at.eye.clone().add(vec(noise(0.012), noise(0.012), noise(0.012)));
    const q = at.turn
      .clone()
      .multiply(
        new T.Quaternion().setFromEuler(new T.Euler(noise(0.006), noise(0.006), noise(0.006))),
      );
    return [...p.toArray(), ...q.toArray()] as number[];
  };
  async function keyframe(at: ReturnType<typeof phoneAt>) {
    const gain = 1 + noise(0.25);
    const big = await photo(960, 720, gain, at.eye, at.turn);
    const thumb = await photo(320, 240, gain, at.eye, at.turn);
    const w = 64,
      h = 48;
    const head = new Uint8Array(24 + 2 * w * h);
    const d = new DataView(head.buffer);
    d.setUint32(0, 0x54324b46);
    d.setUint16(4, w, true);
    d.setUint16(6, h, true);
    K.forEach((k, i) => d.setFloat32(8 + 4 * i, k, true));
    depthOf(w, h, at.eye, at.turn).forEach((v, i) => d.setUint16(24 + 2 * i, v, true));
    const join = (jpeg: Uint8Array) => {
      const all = new Uint8Array(head.length + jpeg.length);
      all.set(head);
      all.set(jpeg, head.length);
      return all.buffer;
    };
    const pose = tracked(at);
    persisted.push({
      at: Date.now() + 1200,
      run: () => {
        const e = element(`kf:${SENSOR}:${String(Date.now())}`, "photo", "keyframe", pose);
        files.set(e.version, join(big));
        small.set(e.version, join(thumb));
        upsert(e);
      },
    });
  }
  async function still(at: ReturnType<typeof phoneAt>) {
    const ms = Date.now();
    const jpeg = await photo(240, 180, 1 + noise(0.25), at.eye, at.turn);
    const text = JSON.stringify({
      ms,
      pose: tracked(at),
      k: K,
      jpeg: btoa(String.fromCharCode(...jpeg)),
    });
    const depth = encode({
      kind: "depth",
      width: 80,
      height: 60,
      ms,
      indices: depthOf(80, 60, at.eye, at.turn),
    });
    const id = "sensor:" + SENSOR;
    await view.surfaces.receive(id, "sid", "depth", depth);
    await view.surfaces.receive(id, "sid", "surface.v1", new TextEncoder().encode(text));
  }

  // ---- the scan, in real time
  const result: Steadiness = {
    frames: 0,
    seconds,
    lost: 0,
    worse: 0,
    worstLook: 0,
    covered: 0,
    error: 0,
    meanError: 0,
    ratios: [],
    log: [],
  };
  const pixels = W * H;
  let inRoom = 0;
  for (let i = 0; i < pixels; i++) if (reference[4 * i + 3]) inRoom++;
  const errors = new Float32Array(pixels).fill(255);
  const LOST = 1,
    WORSE = 2;
  const fate = new Uint8Array(pixels);
  const began = performance.now();
  let nextStill = 0,
    nextKey = 600,
    nextRevise = 500,
    nextSend = 0,
    sum = 0;
  const SETTLE = 4000;
  for (;;) {
    const now = performance.now() - began;
    if (now > seconds * 1000 + SETTLE) break;
    if (now < seconds * 1000) {
      const at = phoneAt(now / (seconds * 1000));
      look(at);
      if (now >= nextStill) {
        nextStill = now + 330;
        await still(at);
      }
      if (now >= nextKey) {
        nextKey = now + 1100;
        await keyframe(at);
      }
      if (now >= nextRevise) {
        nextRevise = now + 500;
        // ARKit revises what the camera sees, about every two seconds each.
        const centre = (p: Patch) => p.points[p.points.length >> 1]!;
        patches
          .filter((p) => p.seen.size > 6)
          .map((p) => ({ p, new: p.seen.size - p.drawnSeen, d: centre(p).distanceTo(at.eye) }))
          .sort((a, b) => b.new - a.new || a.d - b.d)
          .slice(0, 2)
          .forEach(({ p }) => revise(p));
        const known = patches.filter((p) => p.ids.length);
        const again = known[Math.floor(random() * known.length)];
        if (again) revise(again);
      }
    }
    // The room takes about 12 pieces of surface a second.
    if (now >= nextSend) {
      nextSend = now + 80;
      pending.shift()?.();
    }
    while (persisted[0] && persisted[0].at <= Date.now()) persisted.shift()!.run();
    await frame();
    const picture = grab(canvas);
    let covered = 0,
      total = 0;
    fate.fill(0);
    for (let i = 0; i < pixels; i++) {
      if (!reference[4 * i + 3]) continue;
      let off = 0,
        same = 0;
      for (let c = 0; c < 3; c++) {
        off += Math.abs(picture[4 * i + c]! - reference[4 * i + c]!);
        same += Math.abs(picture[4 * i + c]! - bare[4 * i + c]!);
      }
      same += Math.abs(picture[4 * i + 3]! - bare[4 * i + 3]!);
      const empty = same < 8;
      const error = empty ? 255 : off / 3;
      if (!empty) covered++;
      if (empty && errors[i]! < 255) fate[i] = LOST;
      else if (error > errors[i]! + 24) fate[i] = WORSE;
      errors[i] = error;
      total += error;
    }
    // Patches, not single pixels: the outline of anything redrawn moves by a pixel.
    const patch = (kind: number) => {
      let n = 0;
      for (let y = 1; y < H - 1; y++)
        for (let x = 1; x < W - 1; x++) {
          const i = y * W + x;
          if (
            fate[i] === kind &&
            fate[i - 1] === kind &&
            fate[i + 1] === kind &&
            fate[i - W] === kind &&
            fate[i + W] === kind
          )
            n++;
        }
      return n;
    };
    const lost = patch(LOST),
      worse = patch(WORSE);
    result.frames++;
    result.lost += lost / inRoom;
    result.worse += worse / inRoom;
    result.worstLook = Math.max(result.worstLook, (lost + worse) / inRoom);
    result.covered = covered / inRoom;
    result.error = total / inRoom;
    sum += total / inRoom;
    const ratio = Number(host.dataset.pixelRatio ?? 1);
    if (!result.ratios.includes(ratio)) result.ratios.push(ratio);
    result.log.push({
      t: Math.round(now),
      lost: +(lost / inRoom).toFixed(4),
      worse: +(worse / inRoom).toFixed(4),
      covered: +(covered / inRoom).toFixed(3),
    });
  }
  result.meanError = sum / result.frames;
  return result;
}
