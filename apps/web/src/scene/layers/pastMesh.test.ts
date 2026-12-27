import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer } from "three";
import { encode, type Packet } from "@twin/live";
import { memory, type Element, type Snapshot } from "../store";
import { grey } from "./mesh";
import { pastMesh } from "./pastMesh";

const face = { color: 0, values: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2] };
/** x is the version, so what is on screen reads off positions. */
function row(id: string, version: number, from: number, to: number | null): Element {
  return {
    id,
    version,
    layer: "mesh",
    class: "chunk",
    pose: [version, 0, 0, 0, 0, 0, 1],
    bounds: [],
    createdAt: new Date(from).toISOString(),
    supersededAt: to === null ? null : new Date(to).toISOString(),
    provenance: "observed",
    evidenceRefs: [],
  };
}
function fixture(elements: Element[], cap?: number) {
  const state = memory();
  state.store.setState({ review: { elements, events: [] } as unknown as Snapshot });
  const chunk = vi.fn((version: number) =>
    Promise.resolve(encode({ kind: "add", anchor: version, ms: 1, ...face }).slice().buffer),
  );
  const context = {
    state,
    chunk,
    preview: vi.fn(),
    invalidate: vi.fn(),
    read: vi.fn(),
    camera: new PerspectiveCamera(),
    renderer: { domElement: document.createElement("canvas") } as WebGLRenderer,
    gpu: cap === undefined ? undefined : { over: () => false, used: () => 0, cap },
  };
  const layer = pastMesh(context, grey({}));
  const at = (ms: number) => {
    layer.frame(ms);
    return layer.group.children.map((node) => node.position.x).sort((a, b) => a - b);
  };
  return { layer, chunk, at };
}

test("going back to an instant already seen reads nothing and draws it in the same frame", async () => {
  const { layer, chunk, at } = fixture([
    row("mesh:a:1", 1, 0, 100),
    row("mesh:a:2", 2, 0, null),
    row("mesh:a:1", 3, 100, null),
  ]);
  await vi.waitFor(() => expect(at(50)).toEqual([1, 2]));
  await vi.waitFor(() => expect(at(150)).toEqual([2, 3]));
  const reads = chunk.mock.calls.length;
  for (let i = 0; i < 20; i++) {
    expect(at(50)).toEqual([1, 2]);
    expect(at(150)).toEqual([2, 3]);
  }
  expect(chunk).toHaveBeenCalledTimes(reads);
  void layer.dispose?.();
});

test("an earlier surface stands in for one still loading; a later one never does", async () => {
  const { layer, chunk, at } = fixture([row("mesh:a:1", 1, 0, 1e6), row("mesh:a:1", 2, 1e6, null)]);
  await vi.waitFor(() => expect(at(10)).toEqual([1]));
  chunk.mockReturnValueOnce(new Promise(() => undefined));
  expect(at(2e6)).toEqual([1]);

  const later = fixture([row("mesh:a:1", 1, 0, 1e6), row("mesh:a:1", 2, 1e6, null)]);
  await vi.waitFor(() => expect(later.at(2e6)).toEqual([2]));
  later.chunk.mockReturnValueOnce(new Promise(() => undefined));
  expect(later.at(10)).toEqual([]);
  void layer.dispose?.();
  void later.layer.dispose?.();
});

test("what playback is about to need is read before its time", async () => {
  const { layer, chunk, at } = fixture([
    row("mesh:a:1", 1, 0, null),
    row("mesh:a:2", 2, 5000, null),
    row("mesh:a:3", 3, 60_000, null),
  ]);
  await vi.waitFor(() => {
    expect(at(10)).toEqual([1]);
    expect(chunk.mock.calls.map(([version]) => version)).toEqual([1, 2]);
  });
  await vi.waitFor(() => expect(at(5000)).toEqual([1, 2]));
  void layer.dispose?.();
});

test("past the memory budget the pieces unseen for longest go first", async () => {
  const count = 12_000;
  const rows = Array.from({ length: 4 }, (_, i) =>
    row("mesh:a:1", i + 1, i * 1e5, i === 3 ? null : (i + 1) * 1e5),
  );
  // Each piece is about 24 MB against the 64 MB floor.
  const { layer, chunk, at } = fixture(rows, 0);
  const big = encode({
    kind: "add",
    anchor: 1,
    ms: 1,
    color: 0,
    values: new Array<number>(3 * count).fill(0),
    indices: new Array<number>(3 * count).fill(0),
  });
  chunk.mockImplementation(() => Promise.resolve(big.slice().buffer));
  expect(big.length).toBeLessThan(64 * 2 ** 20);
  for (let i = 0; i < 4; i++) await vi.waitFor(() => expect(at(i * 1e5 + 1)).toEqual([i + 1]));
  const reads = chunk.mock.calls.length;
  await vi.waitFor(() => expect(at(3e5 + 1)).toEqual([4]));
  expect(chunk).toHaveBeenCalledTimes(reads);
  void layer.dispose?.();
});

test("the room's packets of an instant replace the stored piece, and only at that instant", async () => {
  const { layer, at } = fixture([row("mesh:a:1", 5, 0, null)]);
  await vi.waitFor(() => expect(at(10)).toEqual([5]));
  const packet = { kind: "add", anchor: 1, ms: 20, ...face } as Packet;
  layer.replay([{ id: "a", packet, color: 0 }]);
  expect(at(20)).toEqual([0]);
  layer.replay([]);
  expect(at(10)).toEqual([5]);
  void layer.dispose?.();
});
