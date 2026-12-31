import type { Schema } from "./access";

interface Choice {
  person: string;
  id: string;
}
const key = "organization";
let current: Choice | undefined;
let revision = 0;
export const selected = () => current?.id;

// A card can be loading while another place is open. Keep successful direct
// reads separate from the tab's organization and discard them on a switch.
export const directPlaces = new Set<string>();

function stored(): Choice | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null") as Choice | null;
    if (value?.person && typeof value.id === "string" && /^[\w-]+$/.test(value.id)) return value;
  } catch {
    // Storage may be disabled for this tab.
  }
}

export function choose(profile?: Schema["MyProfile"]) {
  directPlaces.clear();
  revision++;
  current =
    profile && profile.organization.id !== profile.homeOrganizationId
      ? { person: profile.id, id: profile.organization.id }
      : undefined;
  try {
    if (current) sessionStorage.setItem(key, JSON.stringify(current));
    else sessionStorage.removeItem(key);
  } catch {
    // Keep the choice for this page.
  }
}

/** Validate the tab's choice before publishing the restored bearer. */
export async function resumeSelection(token: string) {
  const start = revision;
  const previous = current;
  const choice = previous ?? stored();
  if (!choice) return;
  const response = await fetch((import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/people/me", {
    headers: { Authorization: "Bearer " + token, "X-Organization": choice.id },
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  // The home profile handles terms recovery during self-hosted sign-in.
  if (
    response.status === 403 &&
    import.meta.env.VITE_AUTH_SELF_HOSTED === "true" &&
    import.meta.env.VITE_LEGAL_LIVE === "true"
  )
    return;
  if (!response.ok && response.status !== 404) throw Error("Account unavailable");
  const profile = response.ok ? ((await response.json()) as Schema["MyProfile"]) : undefined;
  if (revision !== start) return;
  if (
    profile?.id === choice.person &&
    profile.organization.id === choice.id &&
    !profile.organization.purgeAfter
  ) {
    revision++;
    current = choice;
    return profile;
  }
  choose();
  if (previous) window.dispatchEvent(new Event("organization-ended"));
}
