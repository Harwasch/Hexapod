interface Score {
  psnr?: number | null;
  lpips?: number | null;
  depthMm?: number | null;
}
export interface AgentStatus {
  agentEnabled?: boolean;
  tasks: unknown[];
  steps: { action?: string; reason?: string | null }[];
  versions: { n?: number; version?: number; score?: Score | null; before?: Score | null }[];
  lease?: { expires: string; region: string } | null;
  retryAt?: string | null;
  completed: unknown;
  reservedCents: number;
}

export function agentState(status: AgentStatus, now = Date.now()) {
  if (status.agentEnabled === false) return { label: "Off" };
  if (status.lease && Date.parse(status.lease.expires) > now)
    return { label: "Running", detail: status.lease.region };
  if (status.retryAt && Date.parse(status.retryAt) > now) {
    const step = status.steps.at(-1);
    return { label: "Blocked", detail: step?.reason ?? step?.action };
  }
  return { label: status.versions.length ? "Done" : "Idle" };
}
