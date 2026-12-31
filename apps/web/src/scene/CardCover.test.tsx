import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { CardCover } from "./CardCover";
import { cardModel, type SurfaceSource } from "./cardModel";
import { forgetCards } from "./cardCache";

const scene = { id: "loft", name: "Loft", version: 8, createdAt: "2026-12-28T12:00:00Z" };
const agent = { id: "agent:model:desk", layer: "agent/big", provenance: "edited", parts: [{}] };
const scan = { id: "real:scan", layer: "real", class: "mesh-lod" };

function mockSnapshot(elements: unknown[]) {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (url.endsWith("/snapshot")) return Promise.resolve(Response.json({ scene, elements }));
      return Promise.resolve(Response.json({ version: 8, mesh: [] }));
    }),
  );
}

afterEach(async () => {
  cleanup();
  await forgetCards();
  vi.unstubAllGlobals();
});

test.each([true, false])(
  "published model first, then scan if drawing fails (model available: %s)",
  async (ok) => {
    mockSnapshot([scan, agent]);
    const tried: string[] = [];
    const picture = new Blob(["model"]);
    const draw = ({ kind }: SurfaceSource) => {
      tried.push(kind);
      if (!ok && kind === "agent") return Promise.reject(Error("Missing preview"));
      return Promise.resolve({ blob: picture });
    };
    expect(await cardModel(scene.id, new AbortController().signal, draw)).toEqual({
      blob: picture,
      version: 8,
    });
    expect(tried).toEqual(ok ? ["agent"] : ["agent", "scan"]);
  },
);

test("hidden, historical and unpublished objects leave the scan in front", async () => {
  mockSnapshot([
    scan,
    { ...agent, hidden: true },
    { ...agent, supersededAt: scene.createdAt },
    { ...agent, id: "old" },
    { ...agent, provenance: "predicted" },
  ]);
  const draw = vi.fn(() => Promise.resolve({ blob: new Blob(["scan"]) }));
  await cardModel(scene.id, new AbortController().signal, draw);
  expect(draw).toHaveBeenCalledWith({ kind: "scan", rows: [scan] });
  expect(draw).toHaveBeenCalledTimes(1);
});

test.each([true, false])(
  "without surfaces the card uses a photo or its icon (photo: %s)",
  async (photo) => {
    mockSnapshot([]);
    const { container } = render(
      <CardCover live={false} scene={scene} fallback={photo ? "/loft.jpg" : undefined} />,
    );
    await waitFor(() => expect(container.querySelector(".loading")).toBeNull());
    if (photo) expect(container.querySelector("img")).toHaveAttribute("src", "/loft.jpg");
    else expect(container.querySelector(".scene-cover svg")).not.toBeNull();
  },
);

test("a newer snapshot is drawn and saved at its own revision", async () => {
  mockSnapshot([agent]);
  const draw = vi.fn(() => Promise.resolve({ blob: new Blob(["model"]) }));
  expect(await cardModel(scene.id, new AbortController().signal, draw)).toMatchObject({
    version: 8,
  });
  expect(draw).toHaveBeenCalledOnce();
  expect(await cardModel("other", new AbortController().signal, draw)).toBeNull();
  expect(draw).toHaveBeenCalledOnce();
});

test("recording freezes the picture through polls and until the stopped version is ready", async () => {
  let finish!: (response: Response) => void;
  const fetcher = vi.fn((url: string) => {
    if (url.endsWith("/snapshot"))
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    return Promise.resolve(
      url.endsWith("/lod") ? Response.json({ version: 12, mesh: [] }) : new Response("photo"),
    );
  });
  vi.stubGlobal("fetch", fetcher);
  let n = 0;
  vi.stubGlobal("URL", { createObjectURL: () => "blob:" + String(++n), revokeObjectURL: vi.fn() });
  const cover = (version: number, recording: boolean) => (
    <CardCover
      live={recording}
      scene={{
        ...scene,
        version,
        thumbnailVersion: version + 1,
        scanId: "scan",
        stoppedAt: recording ? null : scene.createdAt,
      }}
    />
  );
  const { container, rerender } = render(cover(0, false));
  const photo = () => container.querySelector("img");
  await waitFor(() => expect(photo()).toHaveAttribute("src", "blob:1"));
  for (const v of [1, 4, 9, 11]) rerender(cover(v, true));
  expect(fetcher).toHaveBeenCalledOnce();
  rerender(cover(12, false));
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  expect(photo()).toHaveAttribute("src", "blob:1");
  expect(container.querySelector(".loading")).toBeNull();
  finish(Response.json({ scene: { ...scene, version: 12 }, elements: [] }));
  await waitFor(() => expect(photo()).toHaveAttribute("src", "blob:2"));
  rerender(<CardCover live={false} scene={{ ...scene, id: "other", version: 0 }} />);
  expect(photo()).toBeNull();
});

test("an undecodable cached model falls through to the photo and then the icon", async () => {
  const discard = vi.fn(() => Promise.resolve(true));
  vi.stubGlobal("caches", {
    open: () =>
      Promise.resolve({
        match: () =>
          Promise.resolve(
            new Response("broken", { headers: { "x-version": "8", "x-format": "still-3" } }),
          ),
        delete: discard,
      }),
    delete: () => Promise.resolve(true),
  });
  const revoke = vi.fn();
  vi.stubGlobal("URL", { createObjectURL: () => "blob:broken", revokeObjectURL: revoke });
  const { container } = render(<CardCover live={false} scene={scene} fallback="/loft.jpg" />);
  await waitFor(() => expect(container.querySelector("img")).toHaveAttribute("src", "blob:broken"));
  fireEvent.error(container.querySelector("img")!);
  await waitFor(() => expect(container.querySelector("img")).toHaveAttribute("src", "/loft.jpg"));
  expect(discard).toHaveBeenCalled();
  expect(revoke).toHaveBeenCalledWith("blob:broken");
  fireEvent.error(container.querySelector("img")!);
  expect(container.querySelector(".scene-cover svg")).not.toBeNull();
});
test("a poorly coloured scan yields to the photo and survives an unavailable photo", async () => {
  vi.stubGlobal("caches", {
    open: () =>
      Promise.resolve({
        match: () =>
          Promise.resolve(
            new Response("mesh", {
              headers: { "x-version": "8", "x-format": "still-3", "x-weak": "1" },
            }),
          ),
      }),
    delete: () => Promise.resolve(true),
  });
  vi.stubGlobal("URL", { createObjectURL: () => "blob:mesh", revokeObjectURL: vi.fn() });
  const { container } = render(<CardCover live={false} scene={scene} fallback="/loft.jpg" />);
  await waitFor(() => expect(container.querySelector("img")).toHaveAttribute("src", "/loft.jpg"));
  fireEvent.error(container.querySelector("img")!);
  expect(container.querySelector("img")).toHaveAttribute("src", "blob:mesh");
});

test("opening a recording skips snapshots across polls and draws once when the phone disappears", async () => {
  mockSnapshot([]);
  const cover = (version: number, recording?: boolean) => (
    <CardCover live={recording} scene={{ ...scene, version, scanId: "visit", stoppedAt: null }} />
  );
  const { container, rerender } = render(cover(1));
  expect(container.querySelector(".loading")).not.toBeNull();
  rerender(cover(1, true));
  await waitFor(() => expect(container.querySelector(".loading")).toBeNull());
  for (const version of [2, 3, 4, 7]) rerender(cover(version, true));
  expect(fetch).not.toHaveBeenCalled();
  rerender(cover(8, false));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(
    vi
      .mocked(fetch)
      .mock.calls.filter(([url]) => typeof url === "string" && url.endsWith("/snapshot")),
  ).toHaveLength(1);
});

test("an old model stays visible through recording and decoding its replacement", async () => {
  let revision = 8;
  const match = vi.fn(() =>
    Promise.resolve(
      new Response("model", { headers: { "x-version": String(revision), "x-format": "still-3" } }),
    ),
  );
  vi.stubGlobal("caches", {
    open: () => Promise.resolve({ match }),
    delete: () => Promise.resolve(true),
  });
  const revoke = vi.fn();
  vi.stubGlobal("URL", {
    createObjectURL: () => "blob:" + String(revision),
    revokeObjectURL: revoke,
  });
  let finish!: () => void;
  const decode = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  vi.stubGlobal(
    "Image",
    class {
      decode = decode;
    },
  );
  const { container, rerender, unmount } = render(<CardCover live={false} scene={scene} />);
  const img = () => container.querySelector("img");
  await waitFor(() => expect(img()).toHaveAttribute("src", "blob:8"));
  for (const version of [9, 12, 14])
    rerender(<CardCover live scene={{ ...scene, version, scanId: "live", stoppedAt: null }} />);
  expect(match).toHaveBeenCalledOnce();
  revision = 15;
  rerender(<CardCover live={false} scene={{ ...scene, version: revision }} />);
  await waitFor(() => expect(decode).toHaveBeenCalledOnce());
  expect(img()).toHaveAttribute("src", "blob:8");
  expect(revoke).not.toHaveBeenCalled();
  finish();
  await waitFor(() => expect(img()).toHaveAttribute("src", "blob:15"));
  expect(revoke).toHaveBeenCalledWith("blob:8");
  unmount();
  expect(revoke).toHaveBeenCalledWith("blob:15");
});

test("gallery uses the placed camera in the existing snapshot without a second request", async () => {
  const elements = [scan, { ...scan, id: "real:other" }];
  const fetcher = vi.fn(() =>
    Promise.resolve(
      Response.json({
        scene,
        elements,
        scans: ["scan", "other"].map((id, i) => ({
          id,
          sensorId: id,
          placement: i ? "approximate" : "locked",
          result: i ? "approximate" : "new",
          startedAt: new Date(i * 1000).toISOString(),
          stoppedAt: scene.createdAt,
        })),
        presentSensorIds: ["fixed"],
        sensors: [
          {
            id: "fixed",
            kind: "camera",
            calibration: {
              registration: "registered",
              resolution: [640, 360],
              intrinsics: [500, 500, 320, 180],
            },
          },
        ],
      }),
    ),
  );
  vi.stubGlobal("fetch", fetcher);
  const draw = vi.fn(() => Promise.resolve({ blob: new Blob(["model"]) }));
  await cardModel(scene.id, new AbortController().signal, draw);
  expect(draw).toHaveBeenCalledWith({ kind: "scan", rows: [scan] });
  expect(fetcher).toHaveBeenCalledOnce();
});
