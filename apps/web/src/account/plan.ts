import { customerToken } from "../scene/account";
import { client, Refused } from "./api";
import type { Plan } from "./services";

const origins = {
  invoice: "invoice.stripe.com",
  portal: "billing.stripe.com",
  checkout: "checkout.stripe.com",
};
const statuses = ["Trial", "Active", "Past due", "Read only", "Cancelled", "Purchase order"];
const strings = (...values: unknown[]) =>
  values.every((value) => typeof value === "string" && value.length > 0);
function bound(org: string) {
  if (!org) throw new Refused(404);
  return client(customerToken(), org);
}
export const plan: Plan = {
  async read(org) {
    const data = await bound(org).billing();
    const { status, usage, portal, invoices, offers } = data;
    if (
      !statuses.includes(status) ||
      typeof portal !== "boolean" ||
      ![usage.storageBytes, usage.dailyBuilds, usage.dailyScans, usage.places, usage.seats].every(
        (v) => Number.isSafeInteger(v) && v >= 0,
      ) ||
      !Array.isArray(offers) ||
      !offers.every((o) => strings(o.id, o.name, o.price)) ||
      !Array.isArray(invoices) ||
      !invoices.every((i) => strings(i.id, i.name)) ||
      ![data.trialEnds, data.graceEnds, data.cancelAt].every(
        (t) => t == null || (typeof t === "string" && Number.isFinite(Date.parse(t))),
      )
    )
      throw new Refused(502);
    return {
      status,
      usage,
      portal,
      invoices,
      offers,
      ...(data.trialEnds && { trialEnds: data.trialEnds }),
      ...(data.graceEnds && { graceEnds: data.graceEnds }),
      ...(data.cancelAt && { cancelAt: data.cancelAt }),
    };
  },
  async open(org, action) {
    const { url } = await bound(org).openBilling(action);
    const origin = "https://" + origins[action.type];
    if (
      typeof url !== "string" ||
      !url.startsWith(origin + "/") ||
      /[\s\\]/.test(url) ||
      new URL(url).origin !== origin
    )
      throw new Refused(502);
    location.assign(url);
  },
};
