import type { components } from "@twin/contracts";
import { accountReady } from "../account";
import { AgentConflict, read, sceneBase, SceneError, sceneHeaders } from "../api";

type Schema = components["schemas"];
export type Option = Schema["RouteOption"];
export type Run = Schema["AgentRunRead"];
export type Client = NonNullable<Schema["AgentRunCreate"]["client"]>;
export type Version = Schema["ModelVersion"];

export const routes = { ours: "WorldOps", claude: "My Claude", computer: "My computer" };
export const states = {
  queued: "Queued",
  starting: "Starting",
  running: "Running",
  paused: "Paused",
  done: "Done",
  failed: "Failed",
  cancelled: "Stopped",
};

const reasons = {
  cap_reached: "Build limit reached",
  daily_cap: "Daily limit reached",
  plan_required: "Paid plan",
  allowance_used: "Monthly allowance used",
  plan_limit: "Plan limit reached",
  idle: "Inactive",
  max_age: "Time limit reached",
  agent_disabled: "Agent off",
  no_gain: "No improvement",
  provider_error: "Provider unavailable",
  refusal: "Model declined",
  machine_lost: "Machine disconnected",
  cancelled: "Stopped",
  not_ready: "Unavailable",
  not_offered: "Unavailable",
  run_live: "Already running",
  consent_required: "Consent required",
} satisfies Record<NonNullable<Run["reason"] | Option["reason"]> | "consent_required", string>;

export function reason(code: string) {
  return Object.hasOwn(reasons, code) ? reasons[code as keyof typeof reasons] : "Retry";
}

export function live(run?: Run) {
  return run?.status === "queued" || run?.status === "starting" || run?.status === "running";
}

export function wording(option: Option) {
  if (option.consentVersion !== 1) return;
  return option.route === "ours"
    ? "Photos go to Anthropic and OpenAI. Anthropic keeps them for 30 days, longer if flagged or required by law."
    : "Photos go to your own account, under its privacy settings.";
}

export function fact(option: Option) {
  if (option.reason) return reason(option.reason);
  if (!option.consented && !wording(option)) return "Update required";
  if (option.left == null) return "Unlimited";
  return option.route === "ours"
    ? `${option.left} ${option.left === 1 ? "build" : "builds"} left`
    : `${option.left} left this month`;
}

const base = (id: string) => sceneBase(id) + "/agent";

export async function options(id: string, signal: AbortSignal) {
  try {
    const result = await read<Schema["RunOptions"]>(base(id) + "/options", signal);
    return result.options;
  } catch (error) {
    // Older APIs and people who don't own the place still get the Simulator card.
    if (error instanceof SceneError && [401, 403, 404].includes(error.status)) return [];
    throw error;
  }
}

export async function latest(id: string, signal: AbortSignal) {
  const rows = await read<Run[]>(base(id) + "/runs", signal);
  return rows.find(live) ?? rows[0];
}

export function pollRun(id: string, run: string, signal: AbortSignal) {
  return read<Run>(base(id) + "/runs/" + run, signal);
}

async function change<T>(path: string, method: string, body?: object): Promise<T> {
  await accountReady();
  const response = await fetch(path, {
    method,
    cache: "no-store",
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 409) {
    const problem = (await response.json()) as { code?: string };
    throw new AgentConflict(problem.code);
  }
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as T;
}

export async function start(id: string, option: Option, client?: Client) {
  const { route, consented, consentVersion } = option;
  if (!consented) {
    if (!wording(option)) throw new AgentConflict("consent_required");
    await change(base(id) + "/enabled", "PUT", {
      enabled: true,
      source: "web",
      route,
      textVersion: consentVersion,
    } satisfies Schema["AgentSwitch"]);
  }
  return change<Schema["RunCreated"]>(base(id) + "/runs", "POST", {
    route,
    client,
  } satisfies Schema["AgentRunCreate"]);
}

export function cancel(id: string, run: string) {
  return change<Run>(base(id) + "/runs/" + run, "DELETE");
}

export async function terminal(id: string, run: string) {
  // Reserve the tab during the click, before waiting for the one-use URL.
  const tab = window.open("about:blank", "_blank");
  if (!tab) throw new Error("Popup blocked");
  tab.opener = null;
  try {
    const { url } = await change<Schema["TerminalLink"]>(
      base(id) + "/runs/" + run + "/terminal",
      "POST",
    );
    if (new URL(url).protocol !== "https:") throw new Error("Invalid terminal");
    tab.location.replace(url);
  } catch (error) {
    tab.close();
    throw error;
  }
}
