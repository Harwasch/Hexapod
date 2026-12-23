import { expect, test } from "vitest";
import { agentState, type AgentStatus } from "./agentStatus";

test("lease and retry expire at the boundary, then the last version wins", () => {
  const status: AgentStatus = {
    tasks: [],
    steps: [{ action: "plan" }, { action: "render", reason: "Budget" }],
    versions: [],
    completed: 0,
    reservedCents: 0,
  };
  expect(agentState(status, 0).label).toBe("Idle");
  status.versions.push({ n: 1 });
  status.retryAt = new Date(2000).toISOString();
  status.lease = { expires: new Date(1000).toISOString(), region: "Desk" };
  expect(agentState(status, 999)).toEqual({ label: "Running", detail: "Desk" });
  expect(agentState(status, 1000)).toEqual({ label: "Blocked", detail: "Budget" });
  status.steps.pop();
  expect(agentState(status, 1000).detail).toBe("plan");
  expect(agentState(status, 2000).label).toBe("Done");
});
