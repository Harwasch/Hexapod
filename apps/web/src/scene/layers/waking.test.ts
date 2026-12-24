import { afterEach, describe, expect, it, vi } from "vitest";
import type { Mesh, MeshBasicMaterial, Object3D } from "three";
import type { Packet } from "@twin/live";
import { overall, SETTLE_ITEMS, wakeMachine, waking, WAKING_MAX_MS } from "./waking";

const pose = (x = 0): Packet => ({ kind: "pose", ms: 0, values: [x, 1, 0, 0, 0, 0, 1] });

describe("wakeMachine", () => {
  it("walks joined, pose, coarse, settled", () => {
    const m = wakeMachine();
    expect(m.phase).toBe("idle");
    m.join(100, 2);
    expect(m.phase).toBe("joined");
    m.coarse();
    // Colour waits for a pose to stand on.
    expect(m.phase).toBe("joined");
    m.pose();
    expect(m.phase).toBe("coarse");
    m.content(200, 2);
    expect(m.phase).toBe("coarse");
    // A few slivers of mesh thin the hint but do not end it.
    m.content(250, 2 + SETTLE_ITEMS / 2);
    expect(m.phase).toBe("coarse");
    expect(m.progress(2 + SETTLE_ITEMS / 2)).toBe(0.5);
    m.content(300, 2 + SETTLE_ITEMS);
    expect(m.phase).toBe("settled");
    m.pose();
    m.coarse();
    expect(m.phase).toBe("settled");
  });

  it("goes pose then coarse when the frame decodes after the first pose", () => {
    const m = wakeMachine();
    m.join(0, 0);
    m.pose();
    expect(m.phase).toBe("pose");
    expect(m.posed).toBe(true);
    m.coarse();
    expect(m.phase).toBe("coarse");
  });

  it("ignores poses from a phone that never joined", () => {
    const m = wakeMachine();
    m.pose();
    m.content(0, 5);
    expect(m.phase).toBe("idle");
  });

  it("settles after the cap when nothing is ever built", () => {
    const m = wakeMachine();
    m.join(0, 0);
    m.pose();
    m.content(WAKING_MAX_MS - 1, 0);
    expect(m.phase).toBe("pose");
    m.content(WAKING_MAX_MS + 1, 0);
    expect(m.phase).toBe("settled");
  });

  it("wakes again after leaving", () => {
    const m = wakeMachine();
    m.join(0, 0);
    m.content(1, SETTLE_ITEMS);
    expect(m.phase).toBe("settled");
    m.leave();
    expect(m.phase).toBe("idle");
    m.join(2, 1);
    expect(m.phase).toBe("joined");
    expect(m.posed).toBe(false);
  });

  it("reports the most awake sensor still waking", () => {
    expect(overall([])).toBeNull();
    expect(overall(["settled", "idle"])).toBeNull();
    expect(overall(["joined", "coarse", "pose"])).toBe("coarse");
    expect(overall(["settled", "joined"])).toBe("joined");
  });
});

describe("waking layer", () => {
  afterEach(() => vi.unstubAllGlobals());
  const named = (root: Object3D, name: string) => root.getObjectByName(name);

  function setup(reduced = false) {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: reduced, media: query }));
    let content = 0;
    const invalidate = vi.fn();
    const layer = waking({ invalidate }, () => content);
    return { layer, invalidate, grow: () => (content += SETTLE_ITEMS) };
  }

  it("shows a shimmering marker at the live pose, then fades it once content arrives", () => {
    const { layer, invalidate, grow } = setup();
    layer.join("a", 0);
    expect(layer.frame(0)).toBe("joined");
    // Nothing to draw before a pose.
    expect(named(layer.group, "waking:a")?.visible).toBe(false);
    layer.packet("a", pose(2), 0xffb400);
    expect(layer.frame(10)).toBe("pose");
    const root = named(layer.group, "waking:a");
    expect(root?.visible).toBe(true);
    expect(root?.position.x).toBe(2);
    const ripple = root?.children[0] as Mesh;
    const before = ripple.scale.x;
    invalidate.mockClear();
    vi.useFakeTimers();
    layer.frame(400);
    // The shimmer moves and asks for the next frame, at a gentle rate.
    expect(ripple.scale.x).not.toBe(before);
    expect(invalidate).not.toHaveBeenCalled();
    vi.advanceTimersByTime(50);
    expect(invalidate).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
    grow();
    expect(layer.frame(500)).toBeNull();
    expect(root?.visible).toBe(true);
    layer.frame(500 + 2000);
    expect(root?.visible).toBe(false);
    invalidate.mockClear();
    layer.frame(500 + 3000);
    // Back to on-demand drawing once settled.
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("keeps the marker still and stops the draw loop for reduced motion", () => {
    const { layer, invalidate } = setup(true);
    layer.join("a", 0);
    layer.packet("a", pose(), 0xffb400);
    layer.frame(0);
    const ripple = named(layer.group, "waking:a")?.children[0] as Mesh;
    const scale = ripple.scale.x;
    invalidate.mockClear();
    layer.frame(700);
    layer.frame(1300);
    expect(ripple.scale.x).toBe(scale);
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("projects a coarse colour hint once the preview video decodes", () => {
    setup();
    const draw = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage: draw,
      globalCompositeOperation: "",
      createRadialGradient: () => ({ addColorStop: vi.fn() }),
      fillRect: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const layer2 = waking({ invalidate: vi.fn() }, () => 0);
    const video = { readyState: 4, videoWidth: 1280, videoHeight: 720 } as HTMLVideoElement;
    layer2.join("a", 0);
    layer2.video("a", video);
    layer2.packet("a", pose(), 0xffb400);
    expect(layer2.frame(0)).toBe("coarse");
    const root = named(layer2.group, "waking:a");
    const board = root?.children.find((c) => (c as Mesh).isMesh) as Mesh<never, MeshBasicMaterial>;
    expect(board.visible).toBe(true);
    layer2.frame(600);
    expect(board.material.opacity).toBeGreaterThan(0.5);
    expect(draw).toHaveBeenCalledWith(video, 0, 0, 48, 27);
  });
});
