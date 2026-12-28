// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { AgentCard } from "../AgentCard";
import { sceneBase } from "../api";
import { fact, reason, start, terminal, type Option, type Run } from "./runs";

vi.mock("../RobotCard", () => ({ RobotCard: () => null }));
vi.mock("../account", () => ({ customerToken: () => "customer", accountReady: () => undefined }));

const base = sceneBase("desk") + "/agent";
const ours: Option = {
  route: "ours",
  left: 1,
  available: true,
  consented: false,
  consentVersion: 1,
};
const run: Run = {
  route: "ours",
  status: "running",
  reason: null,
  id: "first",
  capMicrousd: 5000000,
  spentMicrousd: 120000,
  firstVersion: null,
  lastVersion: null,
  saved: false,
  createdAt: "2026-12-01",
  startedAt: null,
  endedAt: null,
};

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function serve(options: Option[], runs: Run[] = []) {
  const request = vi.fn((url: string, init: RequestInit) => {
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer customer");
    if (url === base + "/options") return Promise.resolve(Response.json({ options }));
    if (url === base + "/runs" && !init.method) return Promise.resolve(Response.json(runs));
    if (url === base + "/runs/first") return Promise.resolve(Response.json(runs[0]));
    if (url === base) return Promise.resolve(Response.json({ versions: [] }));
    if (url === base + "/enabled" || url === base + "/runs") {
      options[0]!.consented = false;
      return Promise.resolve(Response.json({ code: "consent_required" }, { status: 409 }));
    }
    throw Error("Unexpected request");
  });
  vi.stubGlobal("fetch", request);
  return request;
}

test("a stale yes refreshes choices without silently retrying consent or creation", async () => {
  const request = serve([{ ...ours, consented: true }]);
  render(<AgentCard id="desk" />);
  fireEvent.click(await screen.findByText("WorldOps"));
  await screen.findByText("Consent required");
  await waitFor(() =>
    expect(request.mock.calls.filter(([url]) => url.endsWith("/options"))).toHaveLength(2),
  );
  fireEvent.click(screen.getByText("WorldOps"));
  fireEvent.click(await screen.findByText("Agree and start"));
  await screen.findByText("Consent required");
  expect(request.mock.calls.filter(([, init]) => init.method).map(([url]) => url)).toEqual([
    base + "/runs",
    base + "/enabled",
  ]);
});

test("an unknown consent version cannot borrow the version 1 wording", async () => {
  const option = { ...ours, consentVersion: 2 };
  const request = serve([option]);
  render(<AgentCard id="desk" />);
  expect(await screen.findByRole("button", { name: /WorldOps.*Update required/ })).toBeDisabled();
  await expect(start("desk", option)).rejects.toMatchObject({ code: "consent_required" });
  expect(request.mock.calls.every(([, init]) => !init.method)).toBe(true);
});

test("polls only live runs at two seconds, suspends on hide, and catches up on return", async () => {
  const rows = [{ ...run }];
  const request = serve([ours], rows);
  const reads = () => request.mock.calls.filter(([url]) => url === base + "/runs/first").length;
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  vi.useFakeTimers();
  render(<AgentCard id="desk" />);
  const tick = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  await tick(0);
  expect(screen.getByText("$0.12 of $5.00")).toBeVisible();
  await tick(1999);
  expect(reads()).toBe(0);
  await tick(1);
  expect(reads()).toBe(1);
  hidden.mockReturnValue(true);
  fireEvent(document, new Event("visibilitychange"));
  await tick(6000);
  expect(reads()).toBe(1);
  rows[0] = { ...run, status: "paused", reason: "plan_limit" };
  hidden.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  await tick(0);
  expect(screen.getByText("Continue")).toBeVisible();
  expect(reads()).toBe(2);
  const count = request.mock.calls.length;
  await tick(10000);
  expect(request.mock.calls).toHaveLength(count);
});

test("a blocked popup mints no link and a failed request closes the blank tab", async () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const fetch = vi.fn(() => Promise.resolve(new Response(null, { status: 503 })));
  vi.stubGlobal("fetch", fetch);
  await expect(terminal("desk", "first")).rejects.toThrow("Popup blocked");
  expect(fetch).not.toHaveBeenCalled();
  const close = vi.fn();
  open.mockReturnValue({ close } as unknown as Window);
  await expect(terminal("desk", "first")).rejects.toMatchObject({ status: 503 });
  expect(close).toHaveBeenCalledOnce();
});

test("route facts handle singular, no allowance, founder and unknown failures", () => {
  expect(fact(ours)).toBe("1 build left");
  expect(fact({ ...ours, left: null })).toBe("Unlimited");
  expect(fact({ ...ours, route: "computer", reason: "allowance_used", left: 0 })).toBe(
    "Monthly allowance used",
  );
  expect(reason("unrecognized")).toBe("Retry");
});
