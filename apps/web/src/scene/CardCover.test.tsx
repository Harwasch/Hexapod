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
      return Promise.resolve(picture);
    };
    expect(await cardModel(scene.id, scene.version, new AbortController().signal, draw)).toBe(
      picture,
    );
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
  const draw = vi.fn(() => Promise.resolve(new Blob(["scan"])));
  await cardModel(scene.id, 8, new AbortController().signal, draw);
  expect(draw).toHaveBeenCalledWith({ kind: "scan", rows: [scan] });
  expect(draw).toHaveBeenCalledTimes(1);
});

test.each([true, false])(
  "without surfaces the card uses a photo or its icon (photo: %s)",
  async (photo) => {
    mockSnapshot([]);
    const { container } = render(
      <CardCover scene={scene} fallback={photo ? "/loft.jpg" : undefined} />,
    );
    await waitFor(() => expect(container.querySelector(".loading")).toBeNull());
    if (photo) expect(container.querySelector("img")).toHaveAttribute("src", "/loft.jpg");
    else expect(container.querySelector(".scene-cover svg")).not.toBeNull();
  },
);

test("a snapshot that advanced past the list version cannot populate the older cache entry", async () => {
  mockSnapshot([agent, scan]);
  const draw = vi.fn();
  expect(await cardModel(scene.id, 7, new AbortController().signal, draw)).toBeNull();
  expect(draw).not.toHaveBeenCalled();
});

test("an undecodable cached model falls through to the photo and then the icon", async () => {
  const discard = vi.fn(() => Promise.resolve(true));
  vi.stubGlobal("caches", {
    open: () =>
      Promise.resolve({
        match: () =>
          Promise.resolve(new Response("broken", { headers: { "x-version": "8-still" } })),
        delete: discard,
      }),
    delete: () => Promise.resolve(true),
  });
  const revoke = vi.fn();
  vi.stubGlobal("URL", { createObjectURL: () => "blob:broken", revokeObjectURL: revoke });
  const { container } = render(<CardCover scene={scene} fallback="/loft.jpg" />);
  await waitFor(() => expect(container.querySelector("img")).toHaveAttribute("src", "blob:broken"));
  fireEvent.error(container.querySelector("img")!);
  await waitFor(() => expect(container.querySelector("img")).toHaveAttribute("src", "/loft.jpg"));
  expect(discard).toHaveBeenCalled();
  expect(revoke).toHaveBeenCalledWith("blob:broken");
  fireEvent.error(container.querySelector("img")!);
  expect(container.querySelector(".scene-cover svg")).not.toBeNull();
});
