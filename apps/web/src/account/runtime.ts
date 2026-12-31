import { clearTrip, resumeTrip } from "./returnTrip";
import { privacy } from "./privacy";
import { plan } from "./plan";
import { hosted, security } from "./hosted";
import type { Services } from "./services";
import { features } from "./access";
import { receive } from "./api";

export const runtime: { env: Record<string, unknown>; services: Services } = {
  env: {
    VITE_ORGANIZATIONS: import.meta.env.VITE_ORGANIZATIONS,
    VITE_AUTH_SELF_HOSTED: import.meta.env.VITE_AUTH_SELF_HOSTED,
    VITE_DATA_EXPORT: import.meta.env.VITE_DATA_EXPORT,
    VITE_LEGAL_LIVE: import.meta.env.VITE_LEGAL_LIVE,
    VITE_BILLING: import.meta.env.VITE_BILLING,
    VITE_SSO: import.meta.env.VITE_SSO,
    VITE_SCIM: import.meta.env.VITE_SCIM,
  },
  services: {},
};
if (runtime.env.VITE_ORGANIZATIONS === "true") {
  if (runtime.env.VITE_DATA_EXPORT === "true") runtime.services.privacy = privacy;
  if (hosted) runtime.services.security = security;
  if (["test", "live"].includes(String(runtime.env.VITE_BILLING))) runtime.services.plan = plan;
}
export function enabled() {
  const { security, privacy, plan } = runtime.services;
  return features(runtime.env, { security: !!security, privacy: !!privacy, plan: !!plan });
}

// Run before the scene router reads location. Keep the receipt across an in-page sign-in.
let sequence = 0;
let receipt: (NonNullable<ReturnType<typeof receive>> & { id: number }) | null = null;
const listeners = new Set<() => void>();
export const current = () => receipt;
export function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
export function discard() {
  if (enabled().organizations) clearTrip();
  receipt = null;
  listeners.forEach((f) => f());
}
function capture() {
  if (!enabled().organizations) return;
  const next = receive();
  if (next) {
    receipt = { ...next, id: ++sequence };
    listeners.forEach((f) => f());
  }
}
if (enabled().organizations) {
  resumeTrip(current, (token) => {
    receipt = { kind: "invite", token, id: ++sequence };
    listeners.forEach((f) => f());
  });
}
capture();
window.addEventListener("hashchange", capture, { capture: true });
