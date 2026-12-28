// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, test, expect, vi } from "vitest";
import { AgentCard } from "./AgentCard";
import { sceneBase } from "./api";
import { useSettings } from "@/state/settings";

const off = {
  options: ["ours", "claude", "computer"].map((route) => ({
    route,
    available: false,
    reason: "not_offered",
    consentVersion: 1,
    consented: false,
  })),
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("one agent card shows the ratchet and queues an authenticated nudge", async () => {
  const token = crypto.randomUUID();
  vi.spyOn(useSettings, "getState").mockReturnValue({
    ...useSettings.getState(),
    writeToken: token,
  });
  const base = sceneBase("desk") + "/agent";
  const score = { psnr: 24, lpips: 0.31, depthMm: 22 };
  const version = {
    region: "desk",
    at: new Date().toISOString(),
    author: "opus",
    reviewer: "astra",
    before: score,
    score,
    changed: ["lamp"],
    removed: [],
  };
  const status = {
    agentEnabled: true,
    tasks: [],
    steps: [{ action: "blocked", reason: "quota", lease: crypto.randomUUID() }],
    versions: [
      { ...version, version: 3 },
      { ...version, version: 4 },
    ],
  };
  const request = vi.fn((url: string) =>
    Promise.resolve(
      Response.json(
        url === base + "/options" ? off : url === base + "/enabled" ? { enabled: true } : status,
      ),
    ),
  );
  vi.stubGlobal("fetch", request);
  render(<AgentCard id="desk" />);
  fireEvent.click(await screen.findByLabelText("Model menu"));
  expect(screen.getByText("blocked quota")).toBeTruthy();
  expect(screen.getByText(/LPIPS 0.310/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Nudge"), { target: { value: " Fix lamp " } });
  fireEvent.click(screen.getByRole("button", { name: "Send nudge" }));
  await waitFor(() => expect(screen.getByLabelText("Nudge")).toHaveValue(""));
  expect(request).toHaveBeenCalledWith(base + "/tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
    body: JSON.stringify({ text: "Fix lamp" }),
  });
});

test("the card shows a spinner while it reads and the offline icon when it cannot", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise<Response>(() => undefined)),
  );
  const { unmount } = render(<AgentCard id="desk" />);
  expect(screen.getByRole("status", { name: "Loading model" })).toBeTruthy();
  unmount();

  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.reject(new TypeError("offline"))),
  );
  render(<AgentCard id="desk" />);
  expect(await screen.findByLabelText("Offline")).toBeTruthy();
  expect(screen.queryByRole("status", { name: "Loading model" })).toBeNull();
});

test("a place without an agent shows no card at all", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(null, { status: 404 }))),
  );
  const { container } = render(<AgentCard id="desk" />);
  await waitFor(() => expect(container.innerHTML).toBe(""));
});

test("an off agent with no model asks first; Build records a Simulator yes, then queues a task", async () => {
  const base = sceneBase("desk") + "/agent";
  const status = { agentEnabled: false, tasks: [], steps: [], versions: [] };
  let enabled = false;
  const request = vi.fn((url: string, init?: RequestInit) => {
    if (url === base + "/options") return Promise.resolve(Response.json(off));
    if (url === base + "/enabled") {
      if (init?.method === "PUT") enabled = true;
      return Promise.resolve(Response.json({ enabled }));
    }
    if (url === base + "/tasks") return Promise.resolve(Response.json({}));
    return Promise.resolve(Response.json(status));
  });
  vi.stubGlobal("fetch", request);
  render(<AgentCard id="desk" />);
  const build = await screen.findByRole("button", { name: "Build" });
  expect(screen.queryByText("WorldOps")).toBeNull();
  expect(request.mock.calls.some(([url]) => url.endsWith("/runs"))).toBe(false);
  // One way to say yes, and it is the one that says what the AI does.
  expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
  fireEvent.click(build);
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      base + "/tasks",
      expect.objectContaining({ method: "POST" }),
    ),
  );
  const calls = request.mock.calls.filter(([, init]) => init?.method);
  expect(calls.map(([url, init]) => [url, init?.body])).toEqual([
    [base + "/enabled", JSON.stringify({ enabled: true, source: "simulator" })],
    [base + "/tasks", JSON.stringify({ source: "simulator" })],
  ]);
  expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
});
