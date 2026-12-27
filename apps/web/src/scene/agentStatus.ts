import type { components } from "@twin/contracts";

export type AgentStatus = components["schemas"]["AgentStatus"];

export function agentState(status: AgentStatus, now = Date.now()) {
  if (status.agentEnabled === false) return { label: "Off" };
  if (status.lease && Date.parse(status.lease.expires) > now)
    return { label: "Running", detail: status.lease.region };
  if (status.retryAt && Date.parse(status.retryAt) > now) {
    const step = status.steps?.at(-1);
    return { label: "Blocked", detail: step?.reason ?? step?.action };
  }
  return { label: status.versions?.length ? "Done" : "Idle" };
}
