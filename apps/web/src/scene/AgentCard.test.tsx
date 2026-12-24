// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, test, expect, vi } from "vitest";
import { AgentCard } from "./AgentCard";
import { sceneBase } from "./api";
import { useSettings } from "@/state/settings";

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
    Promise.resolve(Response.json(url === base + "/enabled" ? { enabled: true } : status)),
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
