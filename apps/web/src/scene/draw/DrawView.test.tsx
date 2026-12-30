import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { DrawView } from "./DrawView";
import { Wipe } from "./Picture";
import type { Job, Request, Status } from "./api";
import { sceneBase } from "../api";
import { useSettings } from "@/state/settings";

const place = crypto.randomUUID();
const base = sceneBase(place) + "/draw";
const sensor = crypto.randomUUID();
const frame: Job["camera"] = {
  width: 1280,
  height: 720,
  fx: 720,
  fy: 720,
  cx: 640,
  cy: 360,
  pose: [1, 1, 1, 0, 0, 0, 1],
};
const status: Status = {
  enabled: true,
  models: ["atlas", "worldverse"],
  requestLimitUsd: 1,
  dailyLimitUsd: 10,
  remainingUsd: 2,
  resetsAt: new Date().toISOString(),
  sensors: [{ id: sensor, name: "Camera", simulated: true }],
};
const id = crypto.randomUUID();
const now = new Date().toISOString();
const job: Job = {
  id,
  model: "atlas",
  camera: frame,
  status: "done",
  stage: "done",
  pictureUrl: base + "/jobs/" + id + "/picture",
  hiddenSensorId: null,
  score: null,
  realPhotoUrl: null,
  realPhotoOffsetMs: null,
  instant: Date.now(),
  createdAt: now,
  deadline: now,
  startedAt: now,
  finishedAt: now,
  reservedUsd: 1,
  costUsd: 1,
  modelVersion: null,
  seconds: 5,
  errorCode: null,
  skipped: [],
};
const active: Job = { ...job, status: "collecting", stage: "preparing", pictureUrl: null };
const view = {
  capture: () => frame,
  show: vi.fn((_camera: Job["camera"], _move?: () => void, paint?: () => void) => {
    paint?.();
    return vi.fn();
  }),
  painted: vi.fn(),
  moved: vi.fn(),
  resize: vi.fn(),
};
const fetcher = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
const token = crypto.randomUUID();

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(useSettings, "getState").mockReturnValue({
    ...useSettings.getState(),
    writeToken: token,
  });
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal(
    "Image",
    class {
      decode = () => Promise.resolve();
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
  vi.stubGlobal(
    "URL",
    class extends URL {
      static override createObjectURL = () => "blob:picture";
      static override revokeObjectURL = vi.fn();
    },
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  fetcher.mockReset();
  vi.clearAllMocks();
  vi.useRealTimers();
});
const advance = (time = 0) => act(() => vi.advanceTimersByTimeAsync(time));
const button = (name: string) => screen.getByRole("button", { name });
async function click(name: string) {
  fireEvent.click(button(name));
  await advance();
}
async function mount(list: Job[] = [], info = status) {
  fetcher.mockResolvedValueOnce(Response.json(info));
  if (info.enabled) fetcher.mockResolvedValueOnce(Response.json(list));
  render(<DrawView place={place} view={view} />);
  await advance();
}

test("disabled status hides all controls and never lists or polls", async () => {
  await mount([], { ...status, enabled: false });
  await advance(60000);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button")).toBeNull();
});

test("resume the active job from the server, use its resolved camera, and stop polling after settlement", async () => {
  const target = { ...frame, cx: 610, fx: 840, pose: [3, 1, 4, 0, 0, 0, 1] };
  await mount([{ ...active, model: "worldverse", hiddenSensorId: sensor }]);
  expect(screen.getByText("Preparing")).toBeVisible();
  expect(view.show).toHaveBeenCalledWith(frame);
  const done = {
    ...job,
    model: "worldverse",
    camera: target,
    hiddenSensorId: sensor,
    realPhotoUrl: base + "/jobs/" + id + "/real-photo",
  };
  fetcher
    .mockResolvedValueOnce(Response.json(done))
    .mockResolvedValueOnce(Response.json(status))
    .mockResolvedValueOnce(new Response("image"))
    .mockResolvedValueOnce(new Response("photo"));
  await advance(1500);
  await advance();
  expect(view.show).toHaveBeenLastCalledWith(target, expect.any(Function), expect.any(Function));
  expect(screen.getByRole("slider", { name: "Real photo / WorldVerse" })).toBeVisible();
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    base + "/status",
    base + "/jobs",
    base + "/jobs/" + id,
    base + "/status",
    job.pictureUrl,
    done.realPhotoUrl,
  ]);
  for (const [, options] of fetcher.mock.calls)
    expect(options.headers).toMatchObject({ Authorization: "Bearer " + token });
  await advance(60000);
  expect(fetcher).toHaveBeenCalledTimes(6);
  await click("Back to 3D");
  expect(button("WorldVerse")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByLabelText("Hidden camera")).toHaveValue(sensor);
});

test("offline retries reuse the POST body, poll retries read only, a terminal failure gets a new key", async () => {
  await mount();
  fireEvent.change(screen.getByLabelText("Hidden camera"), { target: { value: sensor } });
  fetcher.mockRejectedValueOnce(new TypeError());
  await click("Draw this view");
  expect(screen.getByText("Offline")).toBeVisible();
  fetcher.mockResolvedValueOnce(Response.json(active));
  await click("Retry");
  const post = fetcher.mock.calls[2]![1];
  expect(post.method).toBe("POST");
  expect(fetcher.mock.calls[3]![1].body).toBe(post.body);
  const body = JSON.parse(post.body as string) as Request;
  expect(body).toMatchObject({ model: "atlas", camera: frame, hiddenSensorId: sensor });
  fetcher.mockRejectedValueOnce(new TypeError());
  await advance(1500);
  expect(screen.getByText("Offline")).toBeVisible();
  fetcher
    .mockResolvedValueOnce(Response.json({ ...active, status: "failed", stage: "failed" }))
    .mockResolvedValueOnce(Response.json(status));
  await click("Retry");
  await advance(1500);
  expect(fetcher.mock.calls.slice(4, 6).map(([url]) => url)).toEqual([
    base + "/jobs/" + id,
    base + "/jobs/" + id,
  ]);
  expect(screen.getByText("Failed")).toBeVisible();
  fetcher.mockResolvedValueOnce(Response.json(active));
  await click("Retry");
  const retry = JSON.parse(fetcher.mock.calls.at(-1)![1].body as string) as Request;
  expect(retry.idempotencyKey).not.toBe(body.idempotencyKey);
});

test("a full daily reservation is required, and a conflict at submit refreshes without a second POST", async () => {
  await mount([], { ...status, remainingUsd: 0.5 });
  expect(screen.getByText("Daily limit reached")).toBeVisible();
  fetcher.mockResolvedValueOnce(Response.json(status)).mockResolvedValueOnce(Response.json([]));
  await click("Retry");
  fetcher.mockResolvedValueOnce(Response.json({ code: "over_limit" }, { status: 409 }));
  await click("Draw this view");
  expect(screen.getByText("Daily limit reached")).toBeVisible();
  fetcher.mockResolvedValueOnce(Response.json(status)).mockResolvedValueOnce(Response.json([]));
  await click("Retry");
  expect(fetcher.mock.calls.filter(([, spec]) => spec.method === "POST")).toHaveLength(1);
});

test("status and a refused reservation only limit the corresponding model", async () => {
  await mount([], { ...status, remainingUsd: 0, remainingByModelUsd: { atlas: 0, worldverse: 5 } });
  expect(screen.getByText("Daily limit reached")).toBeVisible();
  await click("WorldVerse");
  expect(button("Draw this view")).toBeEnabled();
  fetcher.mockResolvedValueOnce(Response.json({ code: "over_limit" }, { status: 409 }));
  await click("Draw this view");
  expect(screen.getByText("Daily limit reached")).toBeVisible();
  await click("Atlas");
  expect(screen.getByText("Daily limit reached")).toBeVisible();
});

test("an Atlas refusal leaves WorldVerse available", async () => {
  await mount();
  fetcher.mockResolvedValueOnce(Response.json({ code: "over_limit" }, { status: 409 }));
  await click("Draw this view");
  await click("WorldVerse");
  expect(button("Draw this view")).toBeEnabled();
  await click("Atlas");
  expect(screen.getByText("Daily limit reached")).toBeVisible();
});

test("unconfirmed deletions follow the picture and clear after a successful retry", async () => {
  const pending = { ...job, unconfirmedAssets: 3 };
  await mount([pending, { ...job, id: crypto.randomUUID() }]);
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("Atlas 1");
  expect(screen.getByText("3 deletions unconfirmed")).toBeVisible();
  fetcher.mockResolvedValueOnce(Response.json({ ...job, unconfirmedAssets: 1 }));
  await advance(5000);
  expect(screen.getByText("1 deletion unconfirmed")).toBeVisible();
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("Atlas 2");
  expect(screen.queryByText(/unconfirmed/)).toBeNull();
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("Atlas 1");
  fetcher.mockResolvedValueOnce(Response.json({ ...job, unconfirmedAssets: 0 }));
  await advance(5000);
  expect(screen.queryByText(/unconfirmed/)).toBeNull();
});

test("history and scores belong only to the selected model and job", async () => {
  const other = {
    ...job,
    model: "worldverse" as const,
    id: crypto.randomUUID(),
    score: "bad" as const,
  };
  await mount([job, other]);
  expect(screen.queryByLabelText("WorldVerse 1")).toBeNull();
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("Atlas 1");
  fetcher.mockResolvedValueOnce(Response.json({ ...job, score: "good" }));
  const slider = screen.getByRole("slider");
  fireEvent.keyDown(slider, { key: "End" });
  await click("Good");
  expect(slider).toHaveAttribute("aria-valuenow", "100");
  expect(screen.getByRole("slider")).toBe(slider);
  expect(fetcher).toHaveBeenCalledWith(
    base + "/jobs/" + id + "/score",
    expect.objectContaining({ method: "PUT", body: JSON.stringify({ score: "good" }) }),
  );
  expect(button("Good")).toHaveAttribute("aria-pressed", "true");
  await click("Back to 3D");
  await click("WorldVerse");
  expect(screen.queryByLabelText("Atlas 1")).toBeNull();
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("WorldVerse 1");
  expect(button("Good")).toHaveAttribute("aria-pressed", "false");
  expect(button("Bad")).toHaveAttribute("aria-pressed", "true");
  act(() => view.show.mock.calls.at(-1)?.[1]?.());
  expect(screen.queryByRole("slider")).toBeNull();
});

test("the wipe clips the right image, clamps a touch drag and accepts keyboard steps", () => {
  render(<Wipe picture="blob:picture" model="Atlas" />);
  const slider = screen.getByRole("slider", { name: "3D scan / Atlas" });
  slider.setPointerCapture = vi.fn();
  slider.hasPointerCapture = () => true;
  vi.spyOn(slider.parentElement!, "getBoundingClientRect").mockReturnValue(
    new DOMRect(50, 20, 400, 225),
  );
  fireEvent.pointerDown(slider, { pointerType: "touch", pointerId: 2, clientX: 250 });
  fireEvent.pointerMove(slider, { pointerType: "touch", pointerId: 2, clientX: 350 });
  expect(slider).toHaveAttribute("aria-valuenow", "75");
  expect(screen.getByAltText("Atlas")).toHaveStyle({ clipPath: "inset(0 0 0 75%)" });
  fireEvent.pointerMove(slider, { pointerType: "touch", pointerId: 2, clientX: 700 });
  expect(slider).toHaveAttribute("aria-valuenow", "100");
  fireEvent.keyDown(slider, { key: "Home" });
  fireEvent.keyDown(slider, { key: "ArrowRight" });
  expect(slider).toHaveAttribute("aria-valuenow", "1");
});

test.each([new TypeError(), new Response(null, { status: 503 }), new Response("invalid")])(
  "a failed first status read leaves no draw UI (%s)",
  async (failure) => {
    if (failure instanceof Error) fetcher.mockRejectedValueOnce(failure);
    else fetcher.mockResolvedValueOnce(failure);
    const { container } = render(<DrawView place={place} view={view} />);
    await advance();
    expect(container).toBeEmptyDOMElement();
    expect(fetcher).toHaveBeenCalledTimes(1);
  },
);

test("history errors are visible after an enabled status", async () => {
  fetcher.mockResolvedValueOnce(Response.json(status)).mockRejectedValueOnce(new TypeError());
  render(<DrawView place={place} view={view} />);
  await advance();
  expect(screen.getByText("Offline")).toBeVisible();
});

test("a disabled status refresh removes the picture and controls", async () => {
  await mount([active]);
  fetcher
    .mockResolvedValueOnce(Response.json(job))
    .mockResolvedValueOnce(new Response(null, { status: 404 }));
  await advance(1500);
  expect(screen.queryByLabelText("Draw this view")).toBeNull();
});
