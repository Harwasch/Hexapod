import { afterEach, describe, expect, it, vi } from "vitest";
import { SRGBColorSpace, Vector3, type Mesh, type MeshBasicMaterial, type Object3D } from "three";
import type { Packet } from "@twin/live";
import { memory, type Element } from "../store";
import { SETTLE_ITEMS, wakeMachine, waking, WAKING_MAX_MS } from "./waking";

const pose = (x = 0): Packet => ({ kind: "pose", ms: 0, values: [x, 1, 0, 0, 0, 0, 1] });
const empty = { version: 0, elements: [] };
function row(id: string, version: number, layer = "photo", kind = "keyframe"): Element {
  return {
    id,
    version,
    layer,
    class: kind,
    evidenceRefs: [],
    bounds: [],
    pose: [],
    createdAt: new Date(version).toISOString(),
    supersededAt: null,
    provenance: "observed",
  };
}

describe("wakeMachine", () => {
  it("counts only this phone's distinct batches since join, including stored replacements", () => {
    const old = row("mesh:a:0", 10, "mesh", "chunk");
    const m = wakeMachine("a", 100, { version: 10, elements: [old] });
    expect(m.phase).toBe("joined");
    m.pose();
    expect(m.phase).toBe("pose");
    m.coarse();
    for (let i = 1; i <= SETTLE_ITEMS / 2; i++) m.chunk(i);
    m.content(200, {
      version: 13,
      elements: [
        old,
        row("mesh:a:1", 11, "mesh", "chunk"),
        row("mesh:b:5", 12, "mesh", "chunk"),
        row("kf:b:1", 13),
      ],
    });
    expect(m.progress).toBe(0.5);
    expect(m.phase).toBe("coarse");
    for (let i = 5; i < SETTLE_ITEMS; i++) m.chunk(i);
    m.content(300, { version: 14, elements: [row("mesh:a:0", 14, "mesh", "chunk")] });
    m.pose();
    expect(m.phase).toBe("settled");
  });

  it.each([
    row("kf:a:1", 2),
    { ...row("tile:kf:a:1", 2, "photo", "spz"), evidenceRefs: ["kf:a:1"] },
    { ...row("floor", 2, "tiles", "floor"), parts: [{ size: [2, 1, 2], pose: [], color: 0 }] },
  ])("settles on a new $id even if old content disappears", (element) => {
    const m = wakeMachine("a", 0, { version: 1, elements: [row("kf:a:0", 1)] });
    m.content(10, { version: 2, elements: [element] });
    expect(m.phase).toBe("settled");
  });

  it("allows two pulses on a built scene without growth, a minute on an empty one", () => {
    const built = { version: 100, elements: [row("kf:b:1", 90)] };
    const m = wakeMachine("a", 100, built);
    m.content(3299, built);
    expect(m.phase).toBe("joined");
    m.content(3300, built);
    expect(m.phase).toBe("settled");
    const first = wakeMachine("a", 0, {
      version: 12,
      elements: [row("person", 12, "live", "person")],
    });
    first.pose();
    first.content(WAKING_MAX_MS - 1, empty);
    expect(first.phase).toBe("pose");
    first.content(WAKING_MAX_MS, empty);
    expect(first.phase).toBe("settled");
  });
});

describe("waking layer", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });
  const named = (root: Object3D, name: string) => root.getObjectByName(name);
  const board = (root: Object3D) =>
    root.children.find((c) => (c as Mesh).isMesh) as Mesh<never, MeshBasicMaterial>;
  function setup(reduced = false) {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: reduced, media: query }));
    const draw = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage: draw,
      createRadialGradient: () => ({ addColorStop: vi.fn() }),
      fillRect: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const video = document.createElement("video");
    Object.defineProperties(video, {
      readyState: { value: 4 },
      videoWidth: { value: 1280 },
      videoHeight: { value: 720, configurable: true },
    });
    const state = memory();
    const invalidate = vi.fn();
    const layer = waking({ invalidate, state }, () => false);
    const grow = () => state.store.setState({ version: 1, elements: [row("kf:a:1", 1)] });
    return { layer, invalidate, grow, draw, video, state };
  }

  it("throttles shimmer during other draws and releases the marker after fading", () => {
    const { layer, invalidate, grow } = setup();
    layer.join("a", 0);
    expect(layer.frame(0)).toBe("joined");
    const root = named(layer.group, "waking:a")!;
    expect(root.visible).toBe(false);
    layer.packet("a", pose(2), 0xffb400);
    expect(layer.frame(10)).toBe("pose");
    expect(root.visible).toBe(true);
    expect(root.position.x).toBe(2);
    const ripple = root.children[0]!;
    const before = ripple.scale.x;
    invalidate.mockClear();
    vi.advanceTimersByTime(39);
    layer.frame(49);
    expect(ripple.scale.x).toBe(before);
    expect(invalidate).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(invalidate).toHaveBeenCalledTimes(1);
    layer.frame(50);
    expect(ripple.scale.x).not.toBe(before);
    grow();
    expect(layer.frame(500)).toBeNull();
    expect(root.visible).toBe(true);
    layer.frame(1400);
    expect(root.parent).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("follows the live frustum while fading without sampling another frame", () => {
    const { layer, video, draw } = setup();
    layer.join("a", 0);
    layer.packet("a", pose(), 0);
    layer.video("a", video);
    layer.frame(0);
    const root = layer.group.children[0]!;
    const batch = {
      kind: "update" as const,
      ms: 0,
      indices: [0, 1, 2],
      color: 0,
      values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
    };
    for (let anchor = 0; anchor < SETTLE_ITEMS; anchor++) {
      layer.packet("a", { ...batch, anchor }, 0);
    }
    expect(layer.frame(200)).toBeNull();
    const opacity = board(root).material.opacity;
    layer.packet("a", pose(3), 0);
    layer.frame(450);
    expect(root.position.x).toBe(3);
    expect(board(root).material.opacity).toBeLessThan(opacity);
    expect(draw).toHaveBeenCalledTimes(2);
  });

  it("draws the first pose when its keyframe commits in the same frame", () => {
    const { layer, grow } = setup();
    layer.join("a", 0);
    layer.packet("a", pose(), 0);
    grow();
    expect(layer.frame(200)).toBe("pose");
    expect(layer.frame(240)).toBeNull();
  });

  it("holds one decoded frame under reduced motion and schedules only expiry", () => {
    const { layer, invalidate, draw, video } = setup(true);
    layer.join("a", 0);
    layer.video("a", video);
    expect(layer.frame(0)).toBe("joined");
    expect(draw).not.toHaveBeenCalled();
    layer.packet("a", pose(), 0xffb400);
    expect(layer.frame(0)).toBe("coarse");
    const ripple = layer.group.children[0]!.children[0]!;
    const scale = ripple.scale.x;
    invalidate.mockClear();
    layer.frame(1300);
    expect(ripple.scale.x).toBe(scale);
    expect(draw).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(WAKING_MAX_MS - 1);
    expect(invalidate).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(layer.frame(WAKING_MAX_MS)).toBeNull();
    expect(layer.group.children).toHaveLength(0);
  });

  it("keeps joins independent, ignores late events and starts clean on rejoin", () => {
    const { layer, video, grow, draw } = setup();
    layer.video("bridge", video);
    layer.packet("bridge", pose(), 0);
    expect(layer.group.children).toHaveLength(0);
    layer.join("a", 0, false);
    layer.video("a", video);
    layer.packet("a", pose(), 0);
    expect(layer.frame(0)).toBeNull();
    expect(draw).not.toHaveBeenCalled();
    layer.join("b", 10);
    layer.join("a", 20);
    expect(layer.frame(20)).toBe("coarse");
    grow();
    expect(layer.frame(100)).toBe("joined");
    layer.leave("b");
    expect(layer.frame(110)).toBeNull();
    layer.leave("a");
    layer.video("a", video);
    expect(layer.group.children).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
    layer.join("a", 200);
    expect(layer.frame(200)).toBe("joined");
    layer.packet("a", pose(), 0);
    expect(layer.frame(300)).toBe("pose");
    layer.join("a", 2000);
    expect(layer.frame(3400)).toBeNull();
  });

  it("does no hidden work or timeline sampling and never revives an expired marker", () => {
    const { layer, video, state, draw } = setup();
    layer.join("a", 0);
    layer.packet("a", pose(), 0);
    layer.frame(0);
    layer.video("a", video);
    layer.group.visible = false;
    expect(layer.frame(100)).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    expect(draw).not.toHaveBeenCalled();
    state.store.setState({
      review: {
        scene: { name: "Room", id: "one", version: 1, createdAt: new Date(0).toISOString() },
        sensors: [],
        events: [],
        elements: [row("kf:a:1", 1)],
      },
    });
    layer.group.visible = true;
    expect(layer.frame(500)).toBe("coarse");
    layer.group.visible = false;
    layer.frame(600);
    layer.group.visible = true;
    expect(layer.frame(WAKING_MAX_MS + 1000)).toBeNull();
    expect(layer.group.children).toHaveLength(0);
  });

  it("samples immediately then at 4 Hz, facing along the rotated camera's -Z in sRGB", () => {
    const { layer, video, draw } = setup();
    const q = Math.SQRT1_2;
    layer.join("a", 0);
    layer.video("a", video);
    layer.packet("a", { kind: "pose", ms: 0, values: [2, 1, 0, 0, q, 0, q] }, 0);
    expect(layer.frame(0)).toBe("coarse");
    const mesh = board(layer.group.children[0]!);
    expect(mesh.visible).toBe(true);
    expect(mesh.material.map?.colorSpace).toBe(SRGBColorSpace);
    const center = mesh.getWorldPosition(new Vector3());
    expect(center.x).toBeCloseTo(2 - 1.15);
    expect(center.z).toBeCloseTo(0);
    expect(mesh.getWorldDirection(new Vector3()).x).toBeCloseTo(1);
    expect(draw).toHaveBeenCalledWith(video, 0, 0, 48, 27);
    layer.frame(249);
    expect(draw).toHaveBeenCalledTimes(2);
    layer.frame(250);
    expect(draw).toHaveBeenCalledTimes(4);
    layer.frame(600);
    expect(mesh.material.opacity).toBeGreaterThan(0.5);
    layer.video("a", undefined);
    expect(layer.frame(900)).toBe("pose");
    expect(mesh.visible).toBe(false);
    Object.defineProperty(video, "videoHeight", { value: 1920 });
    layer.video("a", video);
    layer.packet("a", { kind: "pose", ms: 1, values: [0, 1, 0, 0, 0, -q, q] }, 0, 90);
    expect(layer.frame(950)).toBe("coarse");
    expect(draw).toHaveBeenCalledWith(video, 0, 0, 27, 48);
    expect(mesh.scale.y).toBeGreaterThan(mesh.scale.x);
    expect(mesh.localToWorld(new Vector3(0, 0.5, 0)).y).toBeCloseTo(1 + (1.15 * 0.36) / 0.51);
  });

  it("releases textures, shared geometry, listeners and the last timer on disposal", () => {
    const { layer, video, invalidate } = setup();
    layer.join("a", 0);
    layer.packet("a", pose(), 0);
    layer.video("a", video);
    layer.frame(0);
    const mesh = board(layer.group.children[0]!);
    const texture = vi.spyOn(mesh.material.map!, "dispose");
    const geometry = vi.spyOn(mesh.geometry, "dispose");
    const material = vi.spyOn(mesh.material, "dispose");
    invalidate.mockClear();
    layer.dispose();
    layer.dispose();
    layer.join("a", 1);
    video.dispatchEvent(new Event("loadeddata"));
    vi.runAllTimers();
    expect(invalidate).not.toHaveBeenCalled();
    expect(texture).toHaveBeenCalledTimes(1);
    expect(geometry).toHaveBeenCalledTimes(1);
    expect(material).toHaveBeenCalledTimes(1);
    expect(layer.group.children).toHaveLength(0);
  });
});
