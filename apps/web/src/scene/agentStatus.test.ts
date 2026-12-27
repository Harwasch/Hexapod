import { expect, test } from "vitest";
import { agentState, type AgentStatus } from "./agentStatus";

function active(): AgentStatus {
  const id = crypto.randomUUID();
  return {
    steps: [
      { seq: 1, action: "building", lease: id },
      { seq: 2, action: "blocked", lease: id, reason: "Budget" },
    ],
    versions: [
      {
        version: 1,
        region: "Desk",
        at: new Date(0).toISOString(),
        author: "opus",
        reviewer: "astra",
        before: { psnr: 17, lpips: 0.42, depthMm: 35 },
        score: { psnr: 24, lpips: 0.31, depthMm: 22 },
        changed: ["lamp"],
        removed: [],
      },
    ],
    lease: {
      id,
      scan: null,
      fingerprint: "desk",
      expires: new Date(1000).toISOString(),
      region: "Desk",
    },
    retryAt: new Date(2000).toISOString(),
  };
}

test("lease and retry expire at the boundary, then the last version wins", () => {
  expect(agentState({ versions: [] }, 0).label).toBe("Idle");
  const status = active();
  expect(agentState(status, 999)).toEqual({ label: "Running", detail: "Desk" });
  expect(agentState(status, 1000)).toEqual({ label: "Blocked", detail: "Budget" });
  status.steps?.pop();
  expect(agentState(status, 1000).detail).toBe("building");
  expect(agentState(status, 2000).label).toBe("Done");
});

test("Off takes precedence over a stale lease, retry and previous versions", () => {
  const status = { ...active(), agentEnabled: false };
  expect(agentState(status, 0)).toEqual({ label: "Off" });
  expect(agentState(status, 1000)).toEqual({ label: "Off" });
  expect(agentState(status, 2000)).toEqual({ label: "Off" });
});
