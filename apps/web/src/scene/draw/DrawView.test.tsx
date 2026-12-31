import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { DrawView } from "./DrawView";
import { DrawPoll } from "./poll";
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
  videos: new Map<string, HTMLVideoElement>(),
  watch: vi.fn((_move: () => void, _touch: () => void) => vi.fn()),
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
const wake = vi.fn();
async function mount(list: Job[] = [], info = status, poll?: DrawPoll) {
  fetcher.mockResolvedValueOnce(Response.json(info));
  if (info.enabled) fetcher.mockResolvedValueOnce(Response.json(list));
  render(<DrawView place={place} view={view} wake={wake} poll={poll} />);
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

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => (resolve = done));
  return { promise, resolve };
}

const priced = {
  ...status,
  remainingByModelUsd: { atlas: 2, worldverse: 3 },
  pictureUsd: { atlas: 0.04, worldverse: 0.03 },
};
const autoJob = { ...job, automatic: true, costUsd: 0.04 };
const submissions = () => fetcher.mock.calls.filter(([url]) => url === base);
function move() {
  act(() => view.watch.mock.calls.at(-1)![0]());
}
function complete(info = priced) {
  fetcher
    .mockResolvedValueOnce(Response.json(autoJob))
    .mockResolvedValueOnce(Response.json(info))
    .mockResolvedValueOnce(new Response("picture"));
}

test.each(["Auto", "Draw this view"])(
  "%s wakes once on acceptance, never on a poll",
  async (action) => {
    await mount([], priced);
    const queued = { ...active, status: "queued", stage: "queued" };
    fetcher
      .mockResolvedValueOnce(Response.json(queued))
      .mockResolvedValueOnce(Response.json(queued));
    await click(action);
    if (action === "Auto") await advance(500);
    expect(wake).toHaveBeenCalledTimes(1);
    await advance(1499);
    expect(fetcher).toHaveBeenCalledTimes(3);
    await advance(1);
    expect(fetcher).toHaveBeenCalledTimes(4);
    expect(wake).toHaveBeenCalledTimes(1);
  },
);

test("Auto is per visit, skips active automatic jobs and is unavailable with a hidden camera", async () => {
  await mount([{ ...active, automatic: true }], priced);
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("50 left")).toBeVisible();
  await click("WorldVerse");
  expect(screen.getByText("100 left")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Hidden camera"), { target: { value: sensor } });
  expect(screen.queryByRole("button", { name: "Auto" })).toBeNull();
  await advance(3000);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(view.show).not.toHaveBeenCalled();
});

test("Auto rests for half a second and never locks, flies, wipes, or redraws an unchanged view", async () => {
  await mount([], priced);
  await click("Auto");
  await advance(300);
  move();
  await advance(499);
  expect(submissions()).toHaveLength(0);
  complete();
  await advance(1);
  expect(JSON.parse(submissions()[0]![1].body as string)).toMatchObject({
    camera: frame,
    automatic: true,
  });
  expect(screen.getByAltText("Atlas")).toBeVisible();
  expect(screen.queryByRole("slider")).toBeNull();
  expect(button("Atlas 1")).toBeEnabled();
  fetcher.mockResolvedValueOnce(Response.json({ ...autoJob, score: "good" }));
  await click("Good");
  expect(button("Good")).toHaveAttribute("aria-pressed", "true");
  await advance(60000);
  expect(submissions()).toHaveLength(1);
  move();
  expect(screen.queryByAltText("Atlas")).toBeNull();
  expect(view.show).not.toHaveBeenCalled();
  await click("Back to 3D");
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("Auto off · Back")).toBeVisible();
  await advance(3000);
  expect(submissions()).toHaveLength(1);
});

test("Auto discards a stale paid draw and sends only the latest resting view after settlement", async () => {
  await mount([], priced);
  fetcher.mockResolvedValueOnce(
    Response.json({ ...active, automatic: true, status: "drawing", stage: "drawing" }),
  );
  await click("Auto");
  await advance(500);
  move();
  await advance(120);
  move();
  await advance(1379);
  expect(submissions()).toHaveLength(1);
  expect(view.show).not.toHaveBeenCalled();
  const newest = { ...frame, fx: 999 };
  vi.spyOn(view, "capture").mockReturnValue(newest);
  fetcher
    .mockResolvedValueOnce(Response.json(autoJob))
    .mockResolvedValueOnce(Response.json(priced))
    .mockResolvedValueOnce(Response.json({ ...active, automatic: true }));
  await advance(1);
  expect(submissions()).toHaveLength(2);
  expect((JSON.parse(submissions()[1]![1].body as string) as Request).camera).toEqual(newest);
  expect(screen.queryByAltText("Atlas")).toBeNull();
  expect(fetcher.mock.calls.some(([url]) => url === job.pictureUrl)).toBe(false);
  fetcher.mockResolvedValueOnce(Response.json({}));
  await click("Auto");
  expect(fetcher.mock.calls.at(-1)![0]).toBe(base + "/jobs/" + id + "/cancel");
  expect(view.show).not.toHaveBeenCalled();
});

test("Auto cancels before authorization even if the POST returns after Back", async () => {
  await mount([], priced);
  const pending = deferred<Response>();
  fetcher.mockReturnValueOnce(pending.promise);
  await click("Auto");
  await advance(500);
  await click("Back to 3D");
  fetcher.mockResolvedValueOnce(Response.json({}));
  pending.resolve(Response.json({ ...active, automatic: true }));
  await advance();
  expect(fetcher.mock.calls.at(-1)![0]).toBe(base + "/jobs/" + id + "/cancel");
  expect(view.show).not.toHaveBeenCalled();
});

test("Auto stops after two terminal failures", async () => {
  await mount([], priced);
  for (let i = 0; i < 2; i++)
    fetcher
      .mockResolvedValueOnce(Response.json({ ...autoJob, status: "failed", errorCode: "no_frame" }))
      .mockResolvedValueOnce(Response.json(priced));
  await click("Auto");
  await advance(2000);
  expect(submissions()).toHaveLength(2);
  expect(screen.getByText("Auto off · Two failures")).toBeVisible();
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
});

test.each(["limit", "conflict", "hidden", "idle", "back"])("Auto stops on %s", async (how) => {
  await mount([], priced);
  if (how === "conflict")
    fetcher.mockResolvedValueOnce(Response.json({ code: "over_limit" }, { status: 409 }));
  else
    complete(
      how === "limit"
        ? { ...priced, remainingByModelUsd: { ...priced.remainingByModelUsd, atlas: 0 } }
        : priced,
    );
  await click("Auto");
  await advance(500);
  if (how === "hidden") {
    vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
  }
  if (how === "back") fireEvent(window, new PopStateEvent("popstate"));
  if (how === "idle") {
    await advance(240000);
    act(() => view.watch.mock.calls.at(-1)![1]());
    await advance(61000);
    expect(button("Auto")).toHaveAttribute("aria-pressed", "true");
    await advance(239000);
  }
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(
    screen.getByText(
      {
        limit: "Daily limit reached",
        conflict: "Daily limit reached",
        hidden: "Auto off · Tab hidden",
        idle: "Auto off · Inactive",
        back: "Auto off · Back",
      }[how]!,
    ),
  ).toBeVisible();
  await advance(4000);
  expect(submissions()).toHaveLength(1);
});

test("a changed live picture persists twice and keeps the old overlay through decode", async () => {
  const video = document.createElement("video");
  Object.defineProperties(video, { readyState: { value: 2 }, videoWidth: { value: 1280 } });
  view.videos.set(sensor, video);
  let delta = 0;
  let exposure = 0;
  const getImageData = vi.fn(() => {
    const data = new Uint8ClampedArray(32 * 18 * 4);
    for (let i = 0; i < data.length; i++)
      data[i] = 70 + exposure + (i < data.length / 2 ? delta : 0) + (i % 5);
    return { data };
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    getImageData,
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D);
  let n = 0;
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => "blob:" + String(++n));
  try {
    await mount([], priced);
    complete();
    await click("Auto");
    await advance(500);
    exposure = 40;
    await advance(2500);
    delta = 50;
    await advance(1000);
    delta = 2;
    await advance(1000);
    delta = 50;
    await advance(1000);
    expect(submissions()).toHaveLength(1);
    const pending = deferred<undefined>();
    vi.stubGlobal(
      "Image",
      class {
        decode = () => pending.promise;
      },
    );
    complete();
    await advance(1000);
    expect(submissions()).toHaveLength(2);
    expect(getImageData.mock.calls.length).toBeLessThanOrEqual(8);
    expect(screen.getByAltText("Atlas")).toHaveAttribute("src", "blob:1");
    pending.resolve(undefined);
    await advance();
    expect(screen.getByAltText("Atlas")).toHaveAttribute("src", "blob:2");
    await advance(5000);
    expect(submissions()).toHaveLength(2);
  } finally {
    view.videos.clear();
  }
});

test("movement cancels a collecting job once and waits for settlement", async () => {
  await mount([], priced);
  fetcher.mockResolvedValueOnce(Response.json({ ...active, automatic: true }));
  await click("Auto");
  await advance(500);
  const failed = { ...autoJob, status: "failed", errorCode: "cancelled", costUsd: 0 };
  fetcher.mockResolvedValueOnce(Response.json(failed));
  move();
  move();
  await advance(1400);
  expect(submissions()).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([url]) => url.endsWith("/cancel"))).toHaveLength(1);
  fetcher.mockResolvedValueOnce(Response.json(failed)).mockResolvedValueOnce(Response.json(priced));
  complete();
  await advance(100);
  expect(submissions()).toHaveLength(2);
  expect(screen.getByAltText("Atlas")).toBeVisible();
});

test("a lost Auto response cannot spend a second time", async () => {
  await mount([], priced);
  fetcher.mockRejectedValueOnce(new TypeError());
  await click("Auto");
  await advance(500);
  await advance(10000);
  expect(submissions()).toHaveLength(1);
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("Auto off · Offline")).toBeVisible();
});

test.each(["Auto", "Draw this view"])(
  "%s reads one current job per settlement burst and falls back after four seconds",
  async (action) => {
    const poll = new DrawPoll();
    poll.setOnline(true);
    await mount([], priced, poll);
    const queued = { ...active, status: "queued", stage: "queued" };
    fetcher.mockImplementation(() => Promise.resolve(Response.json(queued)));
    const reads = () => fetcher.mock.calls.filter(([url]) => url === base + "/jobs/" + id);
    poll.settled();
    await advance();
    expect(reads()).toHaveLength(0);
    await click(action);
    if (action === "Auto") await advance(500);
    await advance(3999);
    expect(reads()).toHaveLength(0);
    await advance(1); // Lost notice.
    expect(reads()).toHaveLength(1);
    for (let i = 0; i < 20; i++) poll.settled();
    await advance();
    expect(reads()).toHaveLength(2);
    expect(reads()[1]![1].headers).toEqual(
      expect.objectContaining({ Authorization: "Bearer " + token }),
    );
    await advance(999);
    poll.settled();
    await advance();
    expect(reads()).toHaveLength(2);
    await advance(1);
    poll.settled();
    await advance();
    expect(reads()).toHaveLength(3);
    expect(submissions()).toHaveLength(1);
    poll.setOnline(false);
    await advance(1499);
    expect(reads()).toHaveLength(3);
    await advance(1);
    expect(reads()).toHaveLength(4);
  },
);

test("a settlement can finish Auto once and leaves no idle reads", async () => {
  const poll = new DrawPoll();
  poll.setOnline(true);
  await mount([], priced, poll);
  fetcher.mockResolvedValueOnce(Response.json({ ...active, automatic: true }));
  await click("Auto");
  await advance(500);
  complete();
  poll.settled();
  await advance();
  expect(screen.getByAltText("Atlas")).toBeVisible();
  const count = fetcher.mock.calls.length;
  await advance(5000);
  poll.settled();
  await advance(5000);
  expect(fetcher).toHaveBeenCalledTimes(count);
});

test.each(["done", "failed"])("Auto stops on unconfirmed deletion after %s", async (state) => {
  await mount([], priced);
  const pending = { ...autoJob, status: state, cleanupPending: true };
  fetcher
    .mockResolvedValueOnce(Response.json(pending))
    .mockResolvedValueOnce(Response.json(priced));
  if (state === "done") fetcher.mockResolvedValueOnce(new Response("picture"));
  await click("Auto");
  await advance(500);
  if (state === "done") expect(screen.getByAltText("Atlas")).toBeVisible();
  expect(screen.queryByText(/unconfirmed/)).toBeNull();
  fetcher.mockResolvedValueOnce(
    Response.json({ ...pending, cleanupPending: false, unconfirmedAssets: 2 }),
  );
  await advance(1500);
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("Auto off · Deletion unconfirmed")).toBeVisible();
  if (state === "done") {
    expect(screen.getByText("2 deletions unconfirmed")).toBeVisible();
    expect(button("Good")).toBeEnabled();
    move();
  }
  await advance(5000);
  expect(submissions()).toHaveLength(1);
});

test("Auto waits for confirmed deletion before drawing the next resting view", async () => {
  await mount([], priced);
  fetcher
    .mockResolvedValueOnce(Response.json({ ...autoJob, cleanupPending: true }))
    .mockResolvedValueOnce(Response.json(priced))
    .mockResolvedValueOnce(new Response("picture"));
  await click("Auto");
  await advance(500);
  move();
  await advance(500);
  expect(submissions()).toHaveLength(1);
  fetcher.mockResolvedValueOnce(Response.json(autoJob));
  complete();
  await advance(1000);
  expect(submissions()).toHaveLength(2);
  expect(screen.getByAltText("Atlas")).toBeVisible();
});

test("history refreshes pending deletions from earlier Auto sessions", async () => {
  await mount([{ ...autoJob, cleanupPending: true }]);
  fetcher.mockResolvedValueOnce(new Response("image"));
  await click("Atlas 1");
  fetcher.mockResolvedValueOnce(Response.json({ ...autoJob, unconfirmedAssets: 1 }));
  await advance(5000);
  expect(screen.getByText("1 deletion unconfirmed")).toBeVisible();
});

test("open view renews slowly until hidden, idle or closed", async () => {
  const send = vi.fn();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  fetcher.mockResolvedValueOnce(Response.json(status)).mockResolvedValueOnce(Response.json([]));
  const rendered = render(<DrawView place={place} view={view} presence={send} />);
  await advance();
  expect(send.mock.calls).toEqual([[true]]);
  for (let i = 0; i < 20; i++) fireEvent.wheel(window);
  await advance(20000);
  expect(send.mock.calls).toEqual([[true], [true]]);
  hidden.mockReturnValue(true);
  fireEvent(document, new Event("visibilitychange"));
  await advance(60000);
  expect(send.mock.calls).toEqual([[true], [true], [false]]);
  hidden.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  expect(send).toHaveBeenLastCalledWith(true);
  await advance(220000);
  expect(send).toHaveBeenLastCalledWith(false);
  send.mockClear();
  await advance(60000);
  expect(send).not.toHaveBeenCalled();
  await click("Auto");
  rendered.unmount();
  await advance(60000);
  expect(send.mock.calls).toEqual([[true], [false]]);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

test("changing groups stops Auto, cancels preparation and disables both ways to submit", async () => {
  const group = crypto.randomUUID();
  fetcher.mockResolvedValueOnce(Response.json(status)).mockResolvedValueOnce(Response.json([]));
  const { rerender } = render(<DrawView place={place} group={group} view={view} />);
  await advance();
  fetcher.mockResolvedValueOnce(Response.json({ ...active, automatic: true }));
  await click("Auto");
  await advance(500);
  expect(fetcher.mock.calls.at(-1)?.[0]).toBe(base + "?sceneGroup=" + group);
  fetcher.mockResolvedValueOnce(Response.json({}));
  rerender(<DrawView place={place} view={view} group="other" aligned={false} />);
  await advance(5000);
  expect(button("Draw this view")).toBeDisabled();
  expect(button("Auto")).toBeDisabled();
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("Not lined up")).toBeVisible();
  await click("Draw this view");
  await click("Auto");
  rerender(<DrawView place={place} group={group} view={view} />);
  await advance(2000);
  expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
  expect(
    fetcher.mock.calls.filter(([, spec]) => spec.method === "POST").map(([url]) => url),
  ).toEqual([base + "?sceneGroup=" + group, base + "/jobs/" + id + "/cancel"]);
});

const context: NonNullable<Job["context"]> = {
  slots: 128,
  live: 2,
  scan: 1,
  photos: [
    { source: "live", sensorId: sensor, offsetMs: -20 },
    { source: "scan", sensorId: sensor, revision: 9 },
    { source: "live", sensorId: sensor, offsetMs: 15 },
  ],
};
test.each(["manual", "history", "Auto"])(
  "the %s bar shows ordered slots only on a recorded picture",
  async (mode) => {
    const recorded = { ...job, context };
    await mount([recorded, { ...job, id: crypto.randomUUID() }]);
    const bar = () => screen.queryByRole("img", { name: /2 live, 1 scan, 125 empty of 128/ });
    expect(bar()).toBeNull();
    if (mode === "history") {
      fetcher.mockResolvedValueOnce(new Response("picture"));
      await click("Atlas 1");
    } else {
      fetcher
        .mockResolvedValueOnce(Response.json({ ...recorded, automatic: mode === "Auto" }))
        .mockResolvedValueOnce(Response.json(status))
        .mockResolvedValueOnce(new Response("picture"));
      await click(mode === "Auto" ? "Auto" : "Draw this view");
      await advance(500);
    }
    expect(bar()).toBeVisible();
    expect(bar()?.textContent).toBe("");
    const paths = bar()!.querySelectorAll("path");
    expect(paths).toHaveLength(3);
    expect(paths[0]?.getAttribute("d")).toMatch(/^M0 .*M6 /);
    expect(paths[1]?.getAttribute("d")).toMatch(/^M3 /);
    expect(paths[2]?.getAttribute("d")?.match(/M/g)).toHaveLength(125);
    fetcher.mockResolvedValueOnce(new Response("earlier"));
    await click("Atlas 2");
    expect(bar()).toBeNull();
    expect(screen.queryByRole("img", { name: /Context photos/ })).toBeNull();
  },
);
