import { stamp } from "./timeline/times";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Profiler } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { useSettings } from "@/state/settings";
import { App } from "./main";
import { PairCode } from "./Pairing";
import { keep } from "./pairing";
import { forgetPrefetched } from "./prefetch";
import { forgetPlaces } from "./remembered";
import { HOVER_INTENT_MS } from "./SceneIndex";
import { join } from "./room";
import { memory, type Snapshot } from "./store";

vi.mock("./room", () => ({ join: vi.fn() }));
const gl = vi.hoisted(() => ({ ok: true }));
vi.mock("./webgl", async (original) => ({
  ...(await original<object>()),
  has3D: () => gl.ok,
}));

const scene = { id: "one", name: "Studio", createdAt: "2026-12-19T13:00:00Z", version: 0 };
const snapshot: Snapshot = { scene, sensors: [], elements: [], events: [] };
const seek = vi.fn(() => Promise.resolve());
const dispose = vi.fn();
const json = (data: unknown) => Promise.resolve(Response.json(data));
function setup(hash = "") {
  history.replaceState(null, "", "/scene.html" + hash);
  vi.mocked(join).mockReturnValue({
    view: {
      navigation: vi.fn(),
      grid: vi.fn(),
      poseGuides: vi.fn(),
      opacity: () => 1,
      fade: vi.fn(),
      flat: () => false,
      projection: vi.fn(),
      axis: () => undefined,
      face: vi.fn(),
      liveSurface: () => [],
      watchFrame: () => () => undefined,
      watchScale: () => () => undefined,
      scale: () => null,
      coverage: () => ({ frames: 0, splats: 0 }),
      visible: vi.fn(),
      cutaway: vi.fn(),
      video: vi.fn(),
      attach: () => ({
        layer: { scenes: vi.fn(), select: vi.fn(), watch: () => () => undefined },
        remove: vi.fn(),
      }),
    },
    state: memory(),
    seek,
    dispose,
  } as unknown as ReturnType<typeof join>);
  const request = vi.fn((url: string) => json(url.endsWith("/snapshot") ? snapshot : []));
  vi.stubGlobal("fetch", request);
  return request;
}
/** The view's status callback. The view joins in an effect, which can run after its heading paints. */
async function joined() {
  await waitFor(() => expect(join).toHaveBeenCalled());
  return vi.mocked(join).mock.calls[0]![2];
}
afterEach(async () => {
  // Unmount now and let a place's teardown (it runs after the next paint) finish here, not in
  // the next test.
  cleanup();
  vi.useRealTimers();
  await new Promise((done) => setTimeout(done, 120));
  forgetPrefetched();
  forgetPlaces();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  useSettings.getState().reset();
  sessionStorage.clear();
});

test("the index sorts by instant and marks only active and simulated scenes", async () => {
  const request = setup();
  request.mockImplementation((url) => {
    if (url.endsWith("/scenes"))
      return json([
        { ...scene, id: "two", name: "Hall", createdAt: "2026-12-19T14:00:00+02:00" },
        { ...scene, captureId: "capture" },
      ]);
    if (url.endsWith("/active")) return json(["one"]);
    if (url.endsWith("/one/sensors")) return json([{ simulated: true }]);
    if (url.includes("/captures")) return json([{ id: "capture", siteId: "site" }]);
    if (url.endsWith("/sites")) return json([{ id: "site", thumbnailUrl: "/photo.jpg" }]);
    return json([]);
  });
  render(<App />);
  const cards = within(await screen.findByRole("list")).getAllByRole("link");
  expect(cards.map((row) => row.getAttribute("href"))).toEqual([
    "scene.html#one",
    "scene.html#two",
  ]);
  expect(await within(cards[0]!).findByText("Live")).toBeVisible();
  expect(await within(cards[0]!).findByText("Simulated")).toBeVisible();
  expect(cards[0]!.querySelector("img")).toHaveAttribute("src", "/photo.jpg");
  expect(cards[1]).toHaveTextContent("Hall");
  expect(screen.getAllByText("Live")).toHaveLength(1);
  expect(join).not.toHaveBeenCalled();
});

test("Places promotes live, then newest scan, and shows only the server's stage fraction", async () => {
  const request = setup();
  const stoppedAt = "2026-12-25T13:00:00Z";
  request.mockImplementation((url) => {
    if (url.endsWith("/scenes"))
      return json([
        { ...scene, name: "Empty", createdAt: "2026-12-28T13:00:00Z" },
        { ...scene, id: "old", name: "Earlier", scanId: "a", stoppedAt: scene.createdAt },
        { ...scene, id: "new", name: "Latest", scanId: "b", stoppedAt },
        { ...scene, id: "live", name: "Live room" },
      ]);
    if (url.endsWith("/active")) return json(["live"]);
    if (url.endsWith("/progress"))
      return json({
        step: "meshing",
        stage: "first",
        updatedAt: stoppedAt,
        fraction: 0.9,
        stageFraction: url.includes("/new/") ? 0.389 : null,
      });
    return json([]);
  });
  render(<App />);
  const list = within(await screen.findByRole("list"));
  expect(await list.findByText("Building 38%")).toBeVisible();
  expect(list.getAllByRole("heading").map((h) => h.textContent)).toEqual([
    "Live room",
    "Latest",
    "Earlier",
    "Empty",
  ]);
  expect(list.getByText("Building")).toBeVisible();
  expect(list.getByRole("progressbar")).toHaveAttribute("value", "0.389");
  expect(list.getByText("Live")).toBeVisible();
});

test("Places dates the latest scan and keeps policies in both the card and account menus", async () => {
  const request = setup();
  const stoppedAt = new Date().toISOString();
  request.mockImplementation((url) =>
    json(
      url.endsWith("/scenes")
        ? [{ ...scene, stoppedAt, scanId: "new", updatedAt: scene.createdAt }]
        : [],
    ),
  );
  render(<App />);
  const card = await screen.findByRole("link", { name: /Studio/ });
  expect(card.querySelector("time")).toHaveTextContent("Today");
  expect(card.querySelector("time")).toHaveAttribute("datetime", stoppedAt);
  const options = screen.getByRole("button", { name: "Options for Studio" });
  expect(screen.queryByRole("link", { name: "Privacy" })).toBeNull();
  fireEvent.click(options);
  for (const name of ["Report", "Privacy", "Terms"])
    expect(screen.getByRole("link", { name })).toBeVisible();
  expect(screen.getByRole("link", { name: "Report" })).toHaveAttribute(
    "href",
    expect.stringContaining("/report?place=one"),
  );
  fireEvent.click(options);
  fireEvent.click(screen.getByRole("button", { name: "Account" }));
  for (const name of ["Report", "Privacy", "Terms"])
    expect(screen.getByRole("link", { name })).toBeVisible();
});

test("place cards poll more slowly, pause in a hidden tab and stop at a failed upload", async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const request = setup();
  let reads = 0;
  request.mockImplementation((url) => {
    if (url.endsWith("/scenes"))
      return json([{ ...scene, scanId: "a", stoppedAt: scene.createdAt }]);
    if (url.endsWith("/progress"))
      return json({
        updatedAt: scene.createdAt,
        ...(++reads === 1 ? { step: "uploading" } : { step: "failed", failedStep: "uploading" }),
      });
    return json([]);
  });
  render(<App />);
  const advance = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  const hide = (value: boolean) => {
    hidden.mockReturnValue(value);
    fireEvent(document, new Event("visibilitychange"));
  };
  await advance(0);
  expect(reads).toBe(1);
  await advance(5000);
  expect(reads).toBe(1);
  hide(true);
  await advance(30000);
  expect(reads).toBe(1);
  hide(false);
  await advance(0);
  expect(reads).toBe(2);
  expect(screen.getByText("Failed")).toBeVisible();
  hide(true);
  hide(false);
  await advance(60000);
  expect(reads).toBe(2);
});

test("only visible cards poll for presence and a hidden tab resumes immediately", async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const request = setup();
  let polls = 0;
  request.mockImplementation((url) => {
    if (url.endsWith("/scenes")) return json([scene]);
    if (url.endsWith("/active")) return json(++polls === 1 ? ["one"] : []);
    return json([]);
  });
  const { unmount } = render(<App />);
  const advance = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  await advance(0);
  expect(screen.getByText("Live")).toBeVisible();
  await advance(5000);
  expect(screen.queryByText("Live")).toBeNull();
  hidden.mockReturnValue(true);
  fireEvent(document, new Event("visibilitychange"));
  await advance(10000);
  expect(polls).toBe(2);
  hidden.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  await advance(0);
  expect(polls).toBe(3);
  unmount();
  await advance(10000);
  expect(polls).toBe(3);
});

test("a place hovered in the list opens on the snapshot read then", async () => {
  await import("./RoomView");
  const request = setup();
  request.mockImplementation((url) =>
    json(url.endsWith("/scenes") ? [scene] : url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  const card = within(await screen.findByRole("list")).getByRole("link");
  const reads = () => request.mock.calls.filter(([url]) => url.endsWith("/snapshot"));
  // Passing over a card reads nothing; resting on it does.
  fireEvent.pointerEnter(card);
  fireEvent.pointerLeave(card);
  await act(() => new Promise((done) => setTimeout(done, HOVER_INTENT_MS + 30)));
  expect(reads()).toHaveLength(0);
  fireEvent.pointerEnter(card);
  await act(() => new Promise((done) => setTimeout(done, HOVER_INTENT_MS + 30)));
  expect(reads()).toHaveLength(1);
  fireEvent.pointerDown(card);
  expect(reads()).toHaveLength(1);
  act(() => {
    history.replaceState(null, "", "/scene.html#one");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await screen.findByRole("heading", { name: scene.name });
  expect(reads()).toHaveLength(1);
});

test("loading and empty states are icons, never blank", async () => {
  await import("./RoomView");
  const request = setup();
  let list!: (response: Response) => void;
  request.mockImplementation((url) =>
    url.endsWith("/scenes")
      ? new Promise<Response>((done) => {
          list = done;
        })
      : json([]),
  );
  const { unmount } = render(<App />);
  expect(await screen.findByRole("status", { name: "Loading places" })).toBeVisible();
  await act(async () => {
    list(Response.json([scene]));
    await Promise.resolve();
  });
  const card = within(await screen.findByRole("list")).getByRole("link");
  // No thumbnail stored: the place icon fills the tile.
  expect(card.querySelector(".scene-cover svg")).not.toBeNull();
  unmount();

  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  expect(screen.getByRole("status", { name: "Connecting" })).toBeVisible();
  // The room is joined in an effect, which can run after the heading shows.
  await waitFor(() => expect(join).toHaveBeenCalled());
  const update = vi.mocked(join).mock.calls.at(-1)![2];
  act(() => update(scene.name, [], "Offline", scene));
  expect(screen.getByLabelText("Offline")).toBeVisible();
  expect(screen.getByRole("button", { name: "Reconnect" })).toBeVisible();
});

test("Back from a place shows the list at once, then refreshes it", async () => {
  await import("./RoomView");
  const request = setup();
  request.mockImplementation((url) =>
    json(url.endsWith("/scenes") ? [scene] : url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  await within(await screen.findByRole("list")).findByText(scene.name);
  act(() => {
    history.replaceState(null, "", "/scene.html#one");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await screen.findByRole("heading", { name: scene.name });
  let list!: (response: Response) => void;
  request.mockImplementation((url) =>
    url.endsWith("/scenes")
      ? new Promise<Response>((done) => {
          list = done;
        })
      : json([]),
  );
  act(() => {
    history.replaceState(null, "", "/scene.html");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  // Shown before the fresh read answers.
  expect(within(screen.getByRole("list")).getByText(scene.name)).toBeVisible();
  expect(screen.queryByRole("status", { name: "Loading places" })).toBeNull();
  await act(async () => {
    list(Response.json([{ ...scene, name: "Renamed" }]));
    await Promise.resolve();
  });
  expect(await within(screen.getByRole("list")).findByText("Renamed")).toBeVisible();
});

test("the Places link goes back without reloading and releases the room", async () => {
  await import("./RoomView");
  const request = setup("#one");
  request.mockImplementation((url) =>
    json(url.endsWith("/scenes") ? [scene] : url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  fireEvent.click(screen.getByRole("link", { name: "Places" }));
  expect(location.hash).toBe("");
  expect(location.pathname).toBe("/scene.html");
  // The list first; the place's teardown after it has painted.
  expect(dispose).not.toHaveBeenCalled();
  expect(await within(await screen.findByRole("list")).findByText(scene.name)).toBeVisible();
  await waitFor(() => expect(dispose).toHaveBeenCalledOnce());
  fireEvent.click(screen.getByRole("button", { name: "Account" }));
  expect(screen.getByRole("link", { name: "Report" })).toHaveAttribute(
    "href",
    expect.stringContaining("/report?place=one"),
  );
});

test("an empty index never starts a room", async () => {
  setup();
  render(<App />);
  expect(await screen.findByText("No places")).toBeVisible();
  expect(join).not.toHaveBeenCalled();
});

test("production keeps the operator key out of normal sign-in", () => {
  setup();
  vi.stubEnv("PROD", true);
  render(<App />);
  expect(screen.queryByLabelText("Write token")).toBeNull();
  expect(screen.queryByText("Use token")).toBeNull();
});

test("production waits for the operator token before discovery", async () => {
  const request = setup("?token");
  vi.stubEnv("PROD", true);
  render(<App />);
  fireEvent.click(screen.getByText("Use phone"));
  expect(screen.queryByLabelText("Write token")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Use token" }));
  const field = screen.getByLabelText("Write token");
  expect(field).toHaveAttribute("type", "password");
  expect(request.mock.calls.map(([url]) => url)).toEqual(["/api/v1/places/pairing/browser"]);
  const value = crypto.randomUUID();
  fireEvent.change(field, { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect(await screen.findByText("No places")).toBeVisible();
  expect(useSettings.getState().writeToken === value).toBe(true);
  expect(join).not.toHaveBeenCalled();
});

test.each([401, 403, 404])("snapshot %i never starts a stage or a timeline", async (status) => {
  setup("#one").mockResolvedValue(new Response(null, { status }));
  render(<App />);
  if (status === 404) {
    expect(await screen.findByText("Place not found")).toBeVisible();
    expect(screen.getByRole("link", { name: "Places" })).toHaveAttribute("href", "scene.html");
  } else expect(await screen.findByText("Sign in")).toBeVisible();
  expect(document.querySelector(".stage,footer")).toBeNull();
  expect(join).not.toHaveBeenCalled();
});

test("a late snapshot cannot reopen a room after navigating back", async () => {
  let resolve!: (response: Response) => void;
  const result = new Promise<Response>((done) => {
    resolve = done;
  });
  setup("#one").mockReturnValueOnce(result);
  render(<App />);
  act(() => {
    history.replaceState(null, "", "/scene.html");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(await screen.findByText("No places")).toBeVisible();
  await act(async () => {
    resolve(Response.json(snapshot));
    await result;
  });
  expect(join).not.toHaveBeenCalled();
  expect(screen.getByText("No places")).toBeVisible();
});

test("a connection failure offers a retry without starting the timeline", async () => {
  setup("#one").mockRejectedValue(new TypeError());
  render(<App />);
  expect(await screen.findByText("Offline")).toBeVisible();
  expect(screen.getByRole("button", { name: "Reconnect" })).toBeVisible();
  expect(join).not.toHaveBeenCalled();
});

test("the timeline only mounts online and stops playback on disconnect", async () => {
  // Load the lazy module before timing assertions on the rendered room.
  await import("./RoomView");
  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  const status = (value: string) => act(() => update(scene.name, [], value, scene));
  status("Connecting");
  expect(screen.queryByRole("slider")).toBeNull();
  expect(seek).not.toHaveBeenCalled();
  status("Online");
  fireEvent.click(screen.getByRole("button", { name: "Play" }));
  expect(screen.getByRole("button", { name: "Pause" })).toBeVisible();
  status("Offline");
  expect(screen.queryByRole("slider")).toBeNull();
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  status("Online");
  expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
  act(() => {
    history.replaceState(null, "", "/scene.html");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(await screen.findByText("No places")).toBeVisible();
  await waitFor(() => expect(dispose).toHaveBeenCalledOnce());
});

test("a poll that changes nothing does not re-render the place", async () => {
  await import("./RoomView");
  setup("#one");
  let commits = 0;
  render(
    <Profiler id="place" onRender={() => commits++}>
      <App />
    </Profiler>,
  );
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  const sensor = {
    id: "phone",
    name: "iPhone",
    kind: "phone",
    simulated: false,
    videoBytes: 0,
    dataBytes: 0,
    rate: 0,
    color: 0xffb400,
    offset: 0,
    rtt: Infinity,
    depth: 0,
    rotation: 0,
    calibration: null,
  } as const;
  // Each poll and stats tick sends fresh copies of the same rows.
  const tick = (name = scene.name) =>
    act(() => update(name, [{ ...sensor }], "Online", { ...scene }));
  tick();
  await act(async () => {
    await Promise.resolve();
  });
  const settled = commits;
  tick();
  tick();
  expect(commits).toBe(settled);
  tick("Renamed");
  expect(commits).toBeGreaterThan(settled);
  expect(screen.getByRole("heading", { name: "Renamed" })).toBeVisible();
});

test("a folded visit stays accessible under the surviving place", async () => {
  const request = setup();
  request.mockImplementation((url) =>
    json(
      url.endsWith("/scenes")
        ? [
            { ...scene, visitCount: 2 },
            { ...scene, id: "old", name: "December", mergedInto: "one" },
          ]
        : [],
    ),
  );
  render(<App />);
  const list = await screen.findByRole("list");
  expect(within(list).getAllByRole("listitem")).toHaveLength(1);
  fireEvent.contextMenu(screen.getByRole("link", { name: /Studio/ }));
  expect(within(list).getByText("2 scans")).toBeVisible();
  expect(list.querySelector('a[href="scene.html#old"]')).toHaveTextContent("December");
});

test("a new place shows its pairing code in the Sensors panel, until a sensor joins", async () => {
  const request = setup("#one");
  const pairing = {
    placeId: "one",
    name: "Studio",
    code: "ABCD-EFGH",
    link: "hex://pair?code=ABCDEFGH",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
    qrSvg: '<svg class="qr-code"></svg>',
  };
  request.mockImplementation((url) =>
    url.endsWith("/browser-camera")
      ? Promise.resolve(new Response(null, { status: 404 }))
      : url.endsWith("/one/pairing")
        ? json(pairing)
        : json(url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  // Not while connecting: a place full of sensors would flash a code.
  expect(screen.queryByTestId("pair-code")).toBeNull();
  const fresh = { ...scene, version: 0 };
  act(() => update(scene.name, [], "Online", fresh));
  await waitFor(() => expect(screen.getByTestId("pair-code")).toHaveTextContent("ABCD-EFGH"));
  const image = screen.getByTestId("pair-qr");
  const svg = decodeURIComponent(image.getAttribute("src") ?? "");
  expect(svg).toContain('xmlns="http://www.w3.org/2000/svg"');
  expect(svg).toContain("qr-code");
  act(() => update(scene.name, [], "Online", { ...scene, version: 3 }));
  expect(screen.queryByTestId("pair-code")).toBeNull();
});

test("an operator place keeps its plain empty state", async () => {
  const request = setup("#one");
  request.mockImplementation((url) =>
    url.endsWith("/pairing")
      ? Promise.resolve(new Response(null, { status: 409 }))
      : json(url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  act(() => update(scene.name, [], "Online", scene));
  expect(await screen.findByText("Waiting for phone")).toBeVisible();
  expect(screen.queryByTestId("pair-code")).toBeNull();
});

test("New place names the place and opens it without showing a code", async () => {
  const request = setup();
  const made = {
    placeId: "new",
    name: "Kitchen",
    code: "WXYZ-2345",
    link: "hex://pair?code=WXYZ2345",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
    qrSvg: "<svg></svg>",
  };
  request.mockImplementation((url) =>
    url.endsWith("/places/pairing")
      ? json(made)
      : json(url.endsWith("/snapshot") ? { ...snapshot, scene: { ...scene, id: "new" } } : []),
  );
  render(<App />);
  await screen.findByText("No places");
  fireEvent.click(screen.getByRole("button", { name: "Scan" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Name", hidden: true }), {
    target: { value: "Kitchen" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create", hidden: true }));
  await vi.waitFor(() => expect(location.hash).toBe("#new"));
  const [, init] = request.mock.calls.find(([url]) =>
    url.endsWith("/places/pairing"),
  ) as unknown as [string, RequestInit];
  expect(init.body).toBe(JSON.stringify({ name: "Kitchen" }));
});

test("a spent code can be replaced before expiry in both views of a place", async () => {
  vi.useFakeTimers();
  const made = {
    placeId: "one",
    name: "Studio",
    code: "ABCD-EFGH",
    link: "hex://pair?code=ABCDEFGH",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
    qrSvg: "<svg></svg>",
  };
  keep(made);
  const request = vi.fn(() => json({ ...made, code: "WXYZ-2345" }));
  vi.stubGlobal("fetch", request);
  render(
    <>
      <PairCode placeId="one" large />
      <PairCode placeId="one" />
    </>,
  );
  expect(screen.getAllByText("ABCD-EFGH")).toHaveLength(2);
  await act(async () => {
    for (const button of screen.getAllByRole("button", { name: "New code" })) {
      fireEvent.click(button);
    }
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(request).toHaveBeenCalledTimes(1);
  expect(screen.getAllByText("WXYZ-2345")).toHaveLength(2);
  await act(() => vi.advanceTimersByTimeAsync(600_000));
  expect(screen.queryByTestId("pair-qr")).toBeNull();
  expect(screen.getAllByText("Expired")).toHaveLength(2);
  expect(request).toHaveBeenCalledTimes(1);
});

test("cached QR markup only renders as an image", () => {
  keep({
    placeId: "one",
    name: "Studio",
    code: "ABCD-EFGH",
    link: "hex://pair?code=ABCDEFGH",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
    qrSvg: "<svg><foreignObject><button>Injected</button></foreignObject></svg>",
  });
  render(<PairCode placeId="one" />);
  expect(screen.queryByText("Injected")).toBeNull();
  expect(screen.getByRole("img", { name: "Pairing QR code" })).toHaveAttribute("src");
});

test("browser approval remembers the issued bearer and never persists the poll secret", async () => {
  vi.useFakeTimers();
  const request = setup();
  vi.stubEnv("PROD", true);
  const token = crypto.randomUUID();
  const pollToken = crypto.randomUUID();
  let polls = 0;
  request.mockImplementation((url) => {
    if (url.endsWith("/browser"))
      return json({
        code: "ABCD-EFGH",
        qrSvg: "<svg/>",
        expiresAt: new Date(Date.now() + 60000).toISOString(),
        pollToken,
      });
    if (url.endsWith("/poll"))
      return ++polls === 1 ? Promise.resolve(new Response(null, { status: 202 })) : json({ token });
    return json([]);
  });
  const view = render(<App />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByRole("img", { name: "Sign in with iPhone" })).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(3000));
  expect(screen.getByText("No places")).toBeVisible();
  expect(useSettings.getState().writeToken).toBe(token);
  const saved = localStorage.getItem("twin.settings.v1");
  expect(saved).toContain(token);
  expect(saved).not.toContain(pollToken);
  view.unmount();
});

test("the first phone scan opens from an empty index, and Back stays on Places", async () => {
  vi.useFakeTimers();
  const request = setup();
  const recording = { ...scene, scanId: "visit" };
  let active = false;
  request.mockImplementation((url) => {
    if (url.endsWith("/scenes")) return json(active ? [recording] : []);
    if (url.endsWith("/active")) return json(active ? [scene.id] : []);
    if (url.endsWith("/snapshot")) return json({ ...snapshot, scene: recording });
    return json([]);
  });
  render(<App />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText("No places")).toBeVisible();
  active = true;
  await act(() => vi.advanceTimersByTimeAsync(5001));
  expect(location.hash).toBe("#one");
  act(() => {
    history.replaceState(null, "", "/scene.html");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await act(() => vi.advanceTimersByTimeAsync(5001));
  expect(location.hash).toBe("");
  expect(screen.getByText("Live")).toBeVisible();
});

test("an offline phone has a last-seen chip and no visible video", async () => {
  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  const device = {
    id: "p",
    name: "Phone",
    fresh: false,
    lastSeen: Date.parse(scene.createdAt),
    rate: 0,
    color: 0xffb400,
    rotation: 0 as const,
    videoBytes: 0,
    dataBytes: 0,
    offset: 0,
    rtt: 0,
    depth: 0,
    simulated: true,
  };
  act(() => update(scene.name, [device], "Online", scene));
  fireEvent.click(screen.getByRole("button", { name: "Enlarge Phone" }));
  expect(screen.getByLabelText("Last seen")).toHaveAttribute(
    "title",
    stamp(Date.parse(scene.createdAt)),
  );
  expect(document.querySelector("video")).not.toBeVisible();
  expect(screen.getByText("Mbit/s")).not.toBeVisible();
  fireEvent.click(screen.getByLabelText("Sensor details"));
  expect(screen.getByText("Mbit/s")).toBeVisible();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByText("Mbit/s")).toBeNull();
});

test("a live phone holds its preview's place until the first video frame", async () => {
  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  const track = { attach: vi.fn(), detach: vi.fn() };
  const device = {
    id: "p",
    name: "Phone",
    fresh: true,
    rate: 0,
    color: 0xffb400,
    rotation: 0 as const,
    videoBytes: 0,
    dataBytes: 0,
    offset: 0,
    rtt: 0,
    depth: 0,
    simulated: false,
  };
  act(() => update(scene.name, [device], "Online", scene));
  // No video track: nothing to wait for.
  expect(screen.queryByRole("status", { name: "Waiting for video" })).toBeNull();
  act(() => update(scene.name, [{ ...device, track } as never], "Online", scene));
  expect(screen.getByRole("status", { name: "Waiting for video" })).toBeVisible();
  const video = document.querySelector("video")!;
  Object.defineProperty(video, "videoWidth", { value: 640 });
  Object.defineProperty(video, "videoHeight", { value: 360 });
  act(() => {
    video.dispatchEvent(new Event("loadedmetadata"));
  });
  expect(screen.queryByRole("status", { name: "Waiting for video" })).toBeNull();
});

test("only the development picker includes JSON observations", async () => {
  setup("?dev=1#one");
  render(<App />);
  fireEvent.click(await screen.findByText("Scan"));
  expect(screen.getByLabelText("Observations")).toHaveAttribute("type", "file");
});

test("an expired browser exchange stops polling without replacing a credential", async () => {
  vi.useFakeTimers();
  const request = setup("?token");
  vi.stubEnv("PROD", true);
  request.mockImplementation((url) =>
    url.endsWith("/browser")
      ? json({
          code: "ABCD-2345",
          qrSvg: "<svg/>",
          pollToken: "poll-secret",
          expiresAt: new Date(Date.now() + 120000).toISOString(),
        })
      : Promise.resolve(new Response(null, { status: 410 })),
  );
  render(<App />);
  fireEvent.click(screen.getByText("Use phone"));
  await act(() => vi.advanceTimersByTimeAsync(0));
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(request).toHaveBeenCalledTimes(2);
  expect(request).toHaveBeenLastCalledWith(
    "/api/v1/places/pairing/browser/poll",
    expect.objectContaining({ body: JSON.stringify({ pollToken: "poll-secret" }) }),
  );
  expect(screen.getByRole("button", { name: "Retry" })).toBeVisible();
  expect(useSettings.getState().writeToken).toBeFalsy();
  fireEvent.click(screen.getByText("Use token"));
  expect(screen.getByLabelText("Write token")).toBeVisible();
});

test("after Stop the status follows the build, then Improve starts one priced job", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const request = setup("#one");
  const stopped = { ...scene, scanId: "a", stoppedAt: scene.createdAt, quality: null };
  const job = (step: string, fraction: number | null = null) => ({
    step,
    fraction,
    failedStep: null,
    error: null,
    updatedAt: new Date().toISOString(),
  });
  let progress: object = { ...job("uploading", 0.42), improve: null };
  const posts: { url: string; body: unknown }[] = [];
  request.mockImplementation((url: string, init?: RequestInit) => {
    if (url.endsWith("/scans/a/progress")) return json(progress);
    if (/browser-camera|pairing/.test(url))
      return Promise.resolve(new Response(null, { status: 404 }));
    if (url.endsWith("/scans/a/improve-options") && posts.length)
      return Promise.resolve(new Response(null, { status: 404 }));
    if (url.endsWith("/scans/a/improve-options"))
      return json({
        options: [
          { id: "detail", label: "More detail", usd: [1, 3], minutes: 25 },
          { id: "area", label: "Focus area", usd: [1, 4], minutes: 30, needsFocus: true },
          { id: "texture", label: "Missing price", minutes: 12 },
          { id: "texture", label: "Missing duration", usd: [1, 2] },
        ],
      });
    if (url.endsWith("/scans/a/improve")) {
      posts.push({ url, body: JSON.parse(init?.body as string) });
      progress = { ...job("ready"), improve: job("aligning") };
      return Promise.resolve(Response.json({ jobId: "j" }, { status: 202 }));
    }
    return json(url.endsWith("/snapshot") ? { ...snapshot, scene: stopped } : []);
  });
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  // The view joins in an effect, which can run after the heading paints.
  const update = await joined();
  const session = vi.mocked(join).mock.results[0]?.value as ReturnType<typeof join>;
  Object.assign(session.view, { centre: () => [1, 0.5, -2] });
  act(() => update(scene.name, [], "Online", stopped));
  const bar = await screen.findByRole("status", { name: "Uploading 42%" });
  expect(bar.textContent).toBe("Uploading");
  expect(screen.getByRole("button", { name: "Scan more" })).toBeVisible();
  // No quality choice, and nothing to improve before the scan is built.
  expect(screen.queryByRole("button", { name: /High|Max|Fast/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Improve/ })).toBeNull();
  progress = { ...job("meshing", 0.3), improve: null };
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByRole("status", { name: "Final model 30%" })).toBeVisible();
  progress = { ...job("ready"), improve: null };
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByRole("status")).toHaveTextContent("Ready");
  // Finished: no more reads.
  const reads = () => request.mock.calls.filter(([url]) => url.endsWith("/progress")).length;
  const settled = reads();
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(reads()).toBe(settled);
  fireEvent.click(screen.getByRole("button", { name: "Place menu" }));
  fireEvent.click(screen.getByRole("button", { name: /Improve/ }));
  const panel = await screen.findByRole("group", { name: "Improve" });
  expect(await within(panel).findByRole("button", { name: /More detail/ })).toHaveTextContent(
    "More detail$1–325 min",
  );
  expect(within(panel).queryByText(/Missing price|Missing duration/)).toBeNull();
  fireEvent.click(within(panel).getByRole("button", { name: /Improve an area/ }));
  fireEvent.click(within(panel).getByRole("button", { name: "4 m" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]!.body).toEqual({ option: "area", focus: { center: [1, 0.5, -2], radiusM: 4 } });
  // The status now follows the Improve job; its button waits for it.
  expect(await screen.findByRole("status", { name: "Aligning photos" })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Improve/ })).toBeNull();
  progress = { ...job("ready"), improve: { ...job("failed"), failedStep: "texturing" } };
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByRole("status")).toHaveTextContent("Scan failed");
  expect(screen.getByRole("status")).toHaveAccessibleDescription("Texturing failed");
  fireEvent.click(screen.getByRole("button", { name: "Place menu" }));
  expect(screen.getByRole("button", { name: /Improve/ })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Improve" }));
  expect(screen.getByRole("switch", { name: "Keep improving" })).toBeVisible();
  await waitFor(() => expect(document.querySelector(".prices-busy")).toBeNull());
  expect(screen.queryByRole("button", { name: /Improve an area/ })).toBeNull();
});

test("a failed build only offers another scan, even with an operator key and a job ID", async () => {
  const request = setup("#one");
  useSettings.getState().set({ writeToken: crypto.randomUUID() });
  const stopped = {
    ...scene,
    scanId: "a",
    stoppedAt: scene.createdAt,
    buildJobId: crypto.randomUUID(),
  };
  request.mockImplementation((url) => {
    if (url.endsWith("/progress"))
      return json({
        step: "failed",
        failedStep: "meshing",
        error: url.includes("/scans/b/") ? "Scan again" : null,
        updatedAt: scene.createdAt,
      });
    return json(url.endsWith("/snapshot") ? { ...snapshot, scene: stopped } : []);
  });
  render(<App />);
  const update = await joined();
  for (const [scanId, words] of [
    ["a", "Mesh failed"],
    ["b", "Scan again"],
  ] as const) {
    act(() => update(scene.name, [], "Online", { ...stopped, scanId }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveAccessibleDescription(words));
    expect(screen.getByRole("status")).toHaveTextContent("Scan failed");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.getByRole("button", { name: "Scan again" })).toBeEnabled();
  }
  fireEvent.click(screen.getByRole("button", { name: "Scan again" }));
  expect(document.querySelector("dialog.add-visit")).toBeInTheDocument();
  expect(request.mock.calls.some(([url]) => url.includes("/jobs/"))).toBe(false);
});

test("an API without the progress route shows no bar and stops asking", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const request = setup("#one");
  const stopped = { ...scene, version: 4, scanId: "a", stoppedAt: scene.createdAt };
  request.mockImplementation((url: string) =>
    url.endsWith("/progress")
      ? Promise.resolve(new Response(null, { status: 404 }))
      : json(url.endsWith("/snapshot") ? { ...snapshot, scene: stopped } : []),
  );
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  const update = await joined();
  act(() => update(scene.name, [], "Online", stopped));
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(request.mock.calls.filter(([url]) => url.endsWith("/progress"))).toHaveLength(1);
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("button", { name: /Improve/ })).toBeNull();
});

test("a phone-authorized browser can read the scan count without delete access", async () => {
  const request = setup();
  useSettings.getState().set({ writeToken: "hex_browser_" + crypto.randomUUID() });
  request.mockImplementation((url) =>
    json(url.endsWith("/scenes") ? [{ ...scene, visitCount: 2 }] : []),
  );
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Options for Studio" }));
  expect(screen.getByText("2 scans")).toBeVisible();
  expect(screen.getByRole("link", { name: "Report" })).toHaveAttribute(
    "href",
    expect.stringContaining("/report?place=one"),
  );
  expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
});

test("phone-authorized browsers only see the place actions they can use", async () => {
  setup("#one");
  useSettings.getState().set({ writeToken: "hex_browser_" + crypto.randomUUID() });
  render(<App />);
  await screen.findByRole("heading", { name: "Studio" });
  expect(screen.queryByRole("button", { name: "Scan" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Place menu" }));
  expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
  expect(screen.queryByRole("switch", { name: "Keep improving" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Improve" }));
  expect(screen.getByRole("switch", { name: "Keep improving" })).toBeVisible();
});

test("a place's thumbnail is read once per tab and shown at once on Back", async () => {
  await import("./RoomView");
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:cover"), revokeObjectURL: vi.fn() }),
  );
  const pictured = { ...scene, thumbnailVersion: 4 };
  const request = setup();
  request.mockImplementation((url) =>
    url.endsWith("/thumbnail/4")
      ? Promise.resolve(new Response("jpeg"))
      : json(url.endsWith("/scenes") ? [pictured] : url.endsWith("/snapshot") ? snapshot : []),
  );
  render(<App />);
  const card = within(await screen.findByRole("list")).getByRole("link");
  await waitFor(() => expect(card.querySelector("img")).toHaveAttribute("src", "blob:cover"));
  act(() => {
    history.replaceState(null, "", "/scene.html#one");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await screen.findByRole("heading", { name: scene.name });
  act(() => {
    history.replaceState(null, "", "/scene.html");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  const again = within(screen.getByRole("list")).getByRole("link");
  expect(again.querySelector("img")).toHaveAttribute("src", "blob:cover");
  expect(request.mock.calls.filter(([url]) => url.endsWith("/thumbnail/4"))).toHaveLength(1);
});

test("a place opens cut away, and Walls brings the near walls back", async () => {
  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: scene.name });
  await joined();
  const session = vi.mocked(join).mock.results[0]?.value as {
    view: { cutaway: ReturnType<typeof vi.fn> };
  };
  expect(session.view.cutaway).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole("button", { name: "Place menu" }));
  const walls = screen.getByRole("switch", { name: "Walls" });
  expect(walls).not.toBeChecked();
  fireEvent.click(walls);
  expect(walls).toBeChecked();
  expect(session.view.cutaway).toHaveBeenLastCalledWith(false);
});

test("a browser without WebGL2 gets one clear message, not a blank place", async () => {
  gl.ok = false;
  try {
    location.hash = "#somewhere";
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("3D unavailable");
    expect(vi.mocked(join)).not.toHaveBeenCalled();
  } finally {
    gl.ok = true;
    location.hash = "";
  }
});

test("the place menu switches to Blender navigation, and this browser remembers it", async () => {
  setup("#one");
  render(<App />);
  await screen.findByRole("heading", { name: "Studio" });
  await joined();
  const { view } = vi.mocked(join).mock.results.at(-1)?.value as {
    view: { navigation: ReturnType<typeof vi.fn>; poseGuides: ReturnType<typeof vi.fn> };
  };
  const { navigation } = view;
  await waitFor(() => expect(navigation).toHaveBeenLastCalledWith("map"));
  fireEvent.click(screen.getByRole("button", { name: "Place menu" }));
  const expert = screen.getByRole("switch", { name: "Expert" });
  expect(expert).not.toBeChecked();
  expect(view.poseGuides).toHaveBeenLastCalledWith(false);
  fireEvent.click(expert);
  expect(expert).toBeChecked();
  expect(screen.getByRole("group", { name: "Expert" })).toBeVisible();
  expect(view.poseGuides).toHaveBeenLastCalledWith(true);
  expect(screen.getByRole("spinbutton", { name: "Real opacity" })).toHaveValue(100);
  expect(screen.getByRole("button", { name: "Perspective", pressed: true })).toBeVisible();
  expect(screen.getByRole("button", { name: "Map" }).getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Blender" }));
  expect(navigation).toHaveBeenLastCalledWith("blender");
  expect(useSettings.getState().navigation).toBe("blender");
  useSettings.getState().set({ navigation: "map" });
});
