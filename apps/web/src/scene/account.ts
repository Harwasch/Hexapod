/** Customer sign-in with Neon Auth (email code). Loaded only when someone signs in.
 *
 * The API accepts the session's short-lived JWT (15 min) as a bearer. It lives in memory
 * only, refreshed before it expires: nothing long-lived is kept in localStorage. */

import { useSettings } from "@/state/settings";

const authUrl = import.meta.env.VITE_NEON_AUTH_URL?.trim() ?? "";
export const customerSignIn = authUrl !== "";

type Client = Awaited<ReturnType<typeof load>>;
let client: Promise<Client> | undefined;
let jwt = "";
/** A session that still owes the sign-up age check: held back from API calls. */
const nothing = { token: "", minAge: 0, ageOwed: false, link: "" };
/** `link` is the operator key saved in this browser, when this sign-in could take over
 * the places it opens (the founder's, made before sign-in existed). */
let pending = nothing;
let founder = false;
let refresh: number | undefined;
const listeners = new Set<() => void>();

async function load() {
  const [{ createAuthClient }, { BetterAuthVanillaAdapter }] = await Promise.all([
    import("@neon/auth"),
    import("@neon/auth/vanilla/adapters"),
  ]);
  return createAuthClient(authUrl, { adapter: BetterAuthVanillaAdapter() });
}
const auth = () => (client ??= load());

/** The bearer for API calls, or "" when signed out. */
export function customerToken(): string {
  return jwt;
}

export function onAccountChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function set(token: string) {
  jwt = token;
  window.clearTimeout(refresh);
  if (token) refresh = window.setTimeout(() => void restore(), 10 * 60_000);
  for (const listener of listeners) listener();
}

const meUrl = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/me";

interface Me {
  ageConfirmed: boolean;
  minAge: number;
  founder?: boolean;
}

async function me(token: string, change?: { path: string; body: object }): Promise<Me> {
  const response = await fetch(meUrl + (change?.path ?? ""), {
    ...(change && { method: "POST", body: JSON.stringify(change.body) }),
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
  });
  if (!response.ok) throw Error("Account unavailable");
  return (await response.json()) as Me;
}

/** Picks up a session from an earlier visit. Resolves true when signed in. A session
 * whose age check is still open is held in `pending` until confirmAge. */
export async function restore(): Promise<boolean> {
  if (!customerSignIn) return false;
  const { data } = await (await auth()).getSession();
  const token = data?.session?.token ?? "";
  if (token && !jwt) {
    const account = await me(token).catch(() => null);
    founder = account?.founder === true;
    const link = account && !account.founder ? operatorKey() : "";
    if (account && (link || !account.ageConfirmed)) {
      pending = { token, minAge: account.minAge, ageOwed: !account.ageConfirmed, link };
      set("");
      refresh = window.setTimeout(() => void restore(), 10 * 60_000);
      return false;
    }
  }
  pending = nothing;
  set(token);
  return jwt !== "";
}

/** The age a new customer must confirm before anything else, or 0 when none is owed. */
export function ageNeeded(): number {
  return pending.token && pending.ageOwed ? pending.minAge : 0;
}

const SEPARATE = "account-separate";

function operatorKey(): string {
  const saved = useSettings.getState().writeToken.trim();
  if (saved.startsWith("hex_browser_") || localStorage.getItem(SEPARATE)) return "";
  return saved;
}

/** Whether to ask if this sign-in should open the places this browser's saved key opens. */
export function linkOffered(): boolean {
  return pending.token !== "" && pending.link !== "";
}

/** The answer. Yes makes this sign-in the owner of those places, on every device. No keeps
 * it a separate customer account and doesn't ask again in this browser. */
export async function answerLink(yes: boolean): Promise<void> {
  const { token, link } = pending;
  if (yes) {
    await me(token, { path: "/founder", body: { operatorToken: link } });
    founder = true;
  } else localStorage.setItem(SEPARATE, "1");
  if (!yes && pending.ageOwed) {
    pending = { ...pending, link: "" };
    return;
  }
  pending = nothing;
  set(token);
}

/** The answer to the sign-up age check. No signs out: the account reaches nothing. */
export async function confirmAge(yes: boolean): Promise<void> {
  const token = pending.token;
  if (!yes) return signOut();
  await me(token, { path: "/age", body: { confirmed: true } });
  pending = nothing;
  set(token);
}

// Email OTP is on in Neon Auth, but its client types don't list the plugin's methods,
// so these call its two routes directly through the client (same cookies and headers).
export class AuthError extends Error {
  constructor(
    message: string,
    readonly code: string,
  ) {
    super(message);
  }
}

async function post(path: string, body: Record<string, string>): Promise<unknown> {
  const { data, error } = await (await auth()).$fetch(path, { method: "POST", body });
  if (error) {
    const { message, code } = error as { message?: string; code?: string };
    throw new AuthError(message ?? "Sign-in failed", code ?? "");
  }
  return data;
}

async function signedIn(): Promise<void> {
  if (!(await restore()) && !pending.token) throw Error("Not signed in");
}

export async function sendCode(email: string): Promise<void> {
  await post("/email-otp/send-verification-otp", { email, type: "sign-in" });
}

export async function verifyCode(email: string, otp: string): Promise<void> {
  await post("/sign-in/email-otp", { email, otp });
  await signedIn();
}

/** Password sign-in. Throws AuthError code EMAIL_NOT_VERIFIED for an unverified address:
 * the caller then sends a code (sendVerification) and verifies it (verifyEmail). */
export async function signInPassword(email: string, password: string): Promise<void> {
  await post("/sign-in/email", { email, password });
  await signedIn();
}

/** A new account with a password. Neon requires the address verified by code first. */
export async function signUpPassword(email: string, password: string): Promise<void> {
  await post("/sign-up/email", { email, password, name: email.split("@")[0] ?? email });
}

export async function sendVerification(email: string): Promise<void> {
  await post("/email-otp/send-verification-otp", { email, type: "email-verification" });
}

/** Verifies the address, then signs in (with the password when verifying did not). */
export async function verifyEmail(email: string, otp: string, password: string): Promise<void> {
  await post("/email-otp/verify-email", { email, otp });
  if (!(await restore()) && !pending.token) await signInPassword(email, password);
}

export async function requestReset(email: string): Promise<void> {
  await post("/email-otp/request-password-reset", { email });
}

export async function resetPassword(email: string, otp: string, password: string): Promise<void> {
  await post("/email-otp/reset-password", { email, otp, password });
  await signInPassword(email, password);
}

// Keep the bridge ticket out of the sign-in provider's callback URL. Restore
// it only in the tab that started sign-in, before the scene route opens.
const BRIDGE_RETURN = "bridge-return";
const bridgeFragment = /^#bridge\/[A-Za-z0-9_-]{43}$/;

export function resumeBridge() {
  const url = new URL(location.href);
  if (!url.searchParams.has(BRIDGE_RETURN)) return;
  const fragment = sessionStorage.getItem(BRIDGE_RETURN);
  sessionStorage.removeItem(BRIDGE_RETURN);
  url.searchParams.delete(BRIDGE_RETURN);
  if (fragment && bridgeFragment.test(fragment)) url.hash = fragment;
  history.replaceState(history.state, "", url);
}

/** Leaves for Google and comes back here; restore() picks the session up on return. */
export async function signInGoogle(): Promise<void> {
  const callback = new URL(location.href);
  if (bridgeFragment.test(callback.hash)) {
    sessionStorage.setItem(BRIDGE_RETURN, callback.hash);
    callback.hash = "";
    callback.searchParams.set(BRIDGE_RETURN, "1");
  }
  const data = (await post("/sign-in/social", {
    provider: "google",
    callbackURL: callback.href,
  })) as { url?: string } | null;
  if (!data?.url) throw Error("Google sign-in unavailable");
  location.assign(data.url);
}

/** Whether this sign-in is the founder's, whose account can't be deleted from here. */
export function ownsFounder(): boolean {
  return founder;
}

/** Every place goes at once; files and rows follow after the restore window. */
export async function deleteAccount(): Promise<void> {
  const response = await fetch(meUrl, {
    method: "DELETE",
    headers: { Authorization: "Bearer " + jwt },
  });
  if (!response.ok) throw Error("Failed");
  await signOut();
}

export async function signOut(): Promise<void> {
  pending = nothing;
  founder = false;
  set("");
  if (client) await (await client).signOut();
}
