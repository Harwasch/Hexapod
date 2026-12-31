import { choose, resumeSelection } from "../account/selection";
import { googleTrip } from "../account/returnTrip";
import type { Schema } from "../account/access";
/** Customer sign-in with Neon Auth (email code). Loaded only when someone signs in.
 *
 * The API accepts the session's short-lived JWT (15 min) as a bearer. It lives in memory
 * only, refreshed before it expires: nothing long-lived is kept in localStorage. */

import {
  hosted,
  bindSession,
  checkPolicy,
  clearSession,
  connection,
  authenticate,
  identity,
} from "../account/hosted";
import { forgetCards } from "./cardCache";
import { forgetPrefetched } from "./prefetch";
import { useSettings } from "@/state/settings";

/** Production names a path on this site (functions/neon-auth/), so the session cookie is
 * this site's own: every iPhone browser drops cookies from another site. */
const authUrl = import.meta.env.VITE_NEON_AUTH_URL?.trim() ?? "";
export const customerSignIn = hosted || authUrl !== "";

type Client = Awaited<ReturnType<typeof load>>;
let client: Promise<Client> | undefined;
let jwt = "";
/** A session that still owes the sign-up age check: held back from API calls. */
const nothing = { token: "", minAge: 0, ageOwed: false, link: "" };
/** `link` is the operator key saved in this browser, when this sign-in could take over
 * the places it opens (the founder's, made before sign-in existed). */
let pending = nothing;
let founder = false;
let email = "";
let expires = 0;
let refresh: number | undefined;
let renewing: Promise<unknown> | undefined;
/** Renewed this long before it expires. */
const EARLY_MS = 2 * 60_000;
const listeners = new Set<() => void>();

async function load() {
  const [{ createAuthClient }, { BetterAuthVanillaAdapter }] = await Promise.all([
    import("@neon/auth"),
    import("@neon/auth/vanilla/adapters"),
  ]);
  return createAuthClient(new URL(authUrl, location.origin).href, {
    adapter: BetterAuthVanillaAdapter(),
  });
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

/** How long a JWT has left. Its own lifetime caps it, for a device whose clock is slow. */
function lifetime(token: string): number {
  try {
    const part = (token.split(".")[1] ?? "").replaceAll("-", "+").replaceAll("_", "/");
    const { exp, iat } = JSON.parse(atob(part)) as { exp: number; iat?: number };
    const left = exp * 1000 - Date.now();
    return iat ? Math.min(left, (exp - iat) * 1000) : left;
  } catch {
    return 15 * 60_000;
  }
}

function schedule(ms: number) {
  window.clearTimeout(refresh);
  refresh = window.setTimeout(() => void renew(), ms);
}

function set(token: string) {
  jwt = token;
  window.clearTimeout(refresh);
  const held = token || pending.token;
  expires = held ? Date.now() + lifetime(held) : 0;
  if (held) schedule(Math.max(expires - Date.now() - EARLY_MS, 30_000));
  for (const listener of listeners) listener();
}

/** One renewal at a time. A failed one leaves the session as it was and tries again. */
function renew(): Promise<unknown> {
  return (renewing ??= restore()
    .catch(() => schedule(30_000))
    .finally(() => (renewing = undefined)));
}

/** Something to wait for when the bearer has expired: phones stop timers in a background
 * tab, so the first request after coming back may find it so. Otherwise nothing. */
export function accountReady(): Promise<unknown> | undefined {
  return expires && expires - Date.now() < 30_000 ? renew() : undefined;
}

const meUrl = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/me";

interface Me {
  ageConfirmed: unknown;
  email?: string;
  accountId?: string;
  minAge: number;
  founder?: boolean;
}

async function me(token: string, change?: { path: string; body: object }): Promise<Me> {
  const response = await fetch(meUrl + (change?.path ?? ""), {
    ...(change && { method: "POST", body: JSON.stringify(change.body) }),
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
  });
  if (!response.ok) throw new AuthError("Account unavailable", "", response.status);
  return (await response.json()) as Me;
}

/** Picks up a session from an earlier visit. Resolves true when signed in. A session
 * whose age check is still open is held in `pending` until confirmAge. Rejects when the
 * sign-in service or the API can't be reached. */
export async function restore(): Promise<boolean> {
  if (!customerSignIn) return false;
  if (hosted) {
    if (!(await connection().resume())) await forget();
    return !!jwt;
  }
  const start = generation;
  // Past the client's own cache, which hands back the old JWT until it has all but expired.
  const client = await auth();
  const data = await answer(
    client.getSession({ fetchOptions: { headers: { "X-Force-Fetch": "1" } } }),
  ).catch(signedOut);
  const token = data?.session?.token ?? "";
  // Only an explicit null, for the answer or its session, ends a session (a 401 reads as one
  // through signedOut). A truncated or malformed refresh must take renew's retry path.
  const none = data === null || (data.session as unknown) === null;
  if (!none && (!token || typeof token !== "string")) throw new AuthError("Incomplete session", "");
  email = data?.user?.email ?? "";
  if (token && !jwt) {
    const account = await me(token);
    founder = account.founder === true;
    const link = account.founder ? "" : operatorKey();
    if (link || !account.ageConfirmed) {
      pending = { token, minAge: account.minAge, ageOwed: !account.ageConfirmed, link };
      set("");
      return false;
    }
  }
  if (import.meta.env.VITE_ORGANIZATIONS === "true") {
    if (start !== generation) return false;
    if (token) await resumeSelection(token);
    else choose();
    if (start !== generation) return false;
  }
  if (!token && jwt) {
    await forget();
    return false;
  }
  pending = nothing;
  set(token);
  return jwt !== "";
}

/** The address signed in with, for the questions and the account menu. */
export function accountEmail(): string {
  return email;
}

/** The age a new customer must confirm before anything else, or 0 when none is owed. */
export function ageNeeded(): number {
  return pending.token && pending.ageOwed ? pending.minAge : 0;
}

const SEPARATE = "account-separate";

function savedKey(): string {
  const saved = useSettings.getState().writeToken.trim();
  return saved.startsWith("hex_browser_") ? "" : saved;
}

function operatorKey(): string {
  return localStorage.getItem(SEPARATE) ? "" : savedKey();
}

/** Whether to ask if this sign-in should open the places this browser's saved key opens. */
export function linkOffered(): boolean {
  return pending.token !== "" && pending.link !== "";
}

/** Whether a sign-in kept separate could still take over the places this browser's saved
 * key opens: the way back from a "no". */
export function linkPossible(): boolean {
  return jwt !== "" && !founder && savedKey() !== "";
}

export async function linkExisting(): Promise<void> {
  await accountReady();
  if (!jwt) throw new AuthError("Signed out", "", 401);
  await me(jwt, { path: "/founder", body: { operatorToken: savedKey() } });
  localStorage.removeItem(SEPARATE);
  founder = true;
  set(jwt);
}

/** The answer. Yes makes this sign-in the owner of those places, on every device. No keeps
 * it a separate customer account and doesn't ask again in this browser. */
export async function answerLink(yes: boolean): Promise<void> {
  await accountReady();
  const { token, link } = pending;
  if (!token) throw new AuthError("Signed out", "", 401);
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
  if (!yes) return signOut();
  await accountReady();
  const token = pending.token;
  if (!token) throw new AuthError("Signed out", "", 401);
  await me(token, { path: "/age", body: { confirmed: true } });
  if (hosted) {
    await connection().restore();
    return;
  }
  pending = nothing;
  set(token);
}

/** Why a step failed: the service's own code, and the HTTP status (0: never answered). */
export class AuthError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

/** The client throws an HTTP failure, with the service's answer as the thrown `error`
 * (its own `code` is a renamed one). Older calls resolve with `error` instead. */
async function answer<T>(call: Promise<{ data: T; error: unknown }>): Promise<T> {
  let failed: unknown;
  try {
    const { data, error } = await call;
    if (!error) return data;
    failed = error;
  } catch (reason) {
    failed = (reason as { error?: unknown }).error ?? reason;
  }
  const { message, code, status } = failed as Partial<AuthError>;
  throw new AuthError(message ?? "Sign-in failed", code ?? "", status);
}

/** No session is an answer, not a failure. */
function signedOut(reason: unknown): null {
  if (reason instanceof AuthError && reason.status === 401) return null;
  throw reason;
}

// Email OTP is on in Neon Auth, but its client types don't list the plugin's methods,
// so these call its two routes directly through the client (same cookies and headers).
async function post(path: string, body: Record<string, string | boolean>): Promise<unknown> {
  const client = await auth();
  return answer(client.$fetch(path, { method: "POST", body }));
}

/** A code works once. When it was accepted but the account couldn't then be read, trying
 * again must not send it a second time and call it wrong. */
let accepted = "";
async function useCode(path: string, email: string, otp: string): Promise<void> {
  const use = path + email + otp;
  if (accepted === use) return;
  await post(path, { email, otp });
  accepted = use;
}

async function signedIn(): Promise<void> {
  if (!(await restore()) && !pending.token) throw Error("Not signed in");
}

export async function sendCode(email: string): Promise<void> {
  if (hosted) return connection().sendCode(email);
  await post("/email-otp/send-verification-otp", { email, type: "sign-in" });
}

export async function verifyCode(email: string, otp: string): Promise<void> {
  if (hosted) return authenticate(email, { otp });
  await useCode("/sign-in/email-otp", email, otp);
  await signedIn();
}

/** Password sign-in. Throws AuthError code EMAIL_NOT_VERIFIED for an unverified address:
 * the caller then sends a code (sendVerification) and verifies it (verifyEmail). */
export async function signInPassword(email: string, password: string): Promise<void> {
  if (hosted) {
    try {
      return await authenticate(email, { password });
    } catch (error) {
      if (error instanceof Error && error.message === "EMAIL_NOT_VERIFIED")
        throw new AuthError("Verify email", "EMAIL_NOT_VERIFIED");
      throw error;
    }
  }
  await post("/sign-in/email", { email, password });
  await signedIn();
}

/** A new account with a password. Neon requires the address verified by code first. */
export async function signUpPassword(email: string, password: string): Promise<void> {
  if (hosted) return connection().register(email, password, email.split("@")[0] ?? email, false);
  await post("/sign-up/email", { email, password, name: email.split("@")[0] ?? email });
}

export async function sendVerification(email: string): Promise<void> {
  if (hosted) return connection().sendVerification(email);
  await post("/email-otp/send-verification-otp", { email, type: "email-verification" });
}

/** Verifies the address, then signs in (with the password when verifying did not). */
export async function verifyEmail(email: string, otp: string, password: string): Promise<void> {
  if (hosted) {
    await connection().verifyAddress(email, otp);
    if (!(await connection().resume())) await signInPassword(email, password);
    return;
  }
  await useCode("/email-otp/verify-email", email, otp);
  if (!(await restore()) && !pending.token) await signInPassword(email, password);
}

export async function requestReset(email: string): Promise<void> {
  if (hosted) return connection().requestPasswordReset(email);
  await post("/email-otp/request-password-reset", { email });
}

export async function resetPassword(email: string, otp: string, password: string): Promise<void> {
  if (hosted) {
    await connection().resetPassword(email, otp, password);
    return signInPassword(email, password);
  }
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
  if (hosted) return connection().social("google");
  const callback = new URL(location.href);
  if (bridgeFragment.test(callback.hash)) {
    sessionStorage.setItem(BRIDGE_RETURN, callback.hash);
    callback.hash = "";
    callback.searchParams.set(BRIDGE_RETURN, "1");
  }
  const save = import.meta.env.VITE_ORGANIZATIONS === "true" ? googleTrip(callback) : undefined;
  const data = (await post("/sign-in/social", {
    provider: "google",
    callbackURL: callback.href,
    // The client would leave by itself as well, for the same address, a moment earlier.
    disableRedirect: true,
  })) as { url?: string } | null;
  if (!data?.url) throw Error("Google sign-in unavailable");
  save?.();
  location.assign(data.url);
}

/** Whether this sign-in is the founder's, whose account can't be deleted from here. */
export function ownsFounder(): boolean {
  return founder;
}

/** Every place goes at once; files and rows follow after the restore window. */
export async function deleteAccount(): Promise<void> {
  await accountReady();
  const response = await fetch(meUrl, {
    method: "DELETE",
    headers: { Authorization: "Bearer " + jwt },
  });
  if (!response.ok) throw Error("Failed");
  // The account is gone either way.
  await signOut().catch(forget);
}

let generation = 0;
if (hosted)
  bindSession(async (token, expected) => {
    const start = generation;
    const recover = async (kind: "deletion" | "terms") => {
      if (expected || import.meta.env.VITE_DATA_EXPORT !== "true")
        throw new AuthError("Account unavailable", "", 401);
      const status = await fetch(meUrl.replace(/me$/, "privacy/pending"), {
        headers: { Authorization: "Bearer " + token },
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
      });
      if (!status.ok) throw new AuthError("Account unavailable", "", status.status);
      const result = (await status.json()) as Schema["PendingPrivacy"];
      if (
        start !== generation ||
        expected !== identity() ||
        !(kind === "deletion"
          ? result.deletionAt
          : import.meta.env.VITE_LEGAL_LIVE === "true" && result.terms.length)
      )
        throw Error();
      pending = nothing;
      set(token);
      return "";
    };
    let info: Me;
    try {
      info = await me(token);
    } catch (error) {
      if (
        error instanceof AuthError &&
        error.status === 401 &&
        import.meta.env.VITE_DATA_EXPORT === "true"
      )
        return recover("deletion");
      throw error;
    }
    if (start !== generation || expected !== identity()) throw Error();
    if (
      info.ageConfirmed === false &&
      !expected &&
      Number.isInteger(info.minAge) &&
      info.minAge > 0
    ) {
      pending = { token, minAge: info.minAge, ageOwed: true, link: "" };
      email = info.email ?? "";
      set("");
      return "";
    }
    if (info.ageConfirmed !== true) throw Error();
    let profile = await resumeSelection(token);
    if (!profile) {
      const response = await fetch(
        (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/people/me",
        {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
          credentials: "omit",
          redirect: "error",
        },
      );
      if (
        response.status === 403 &&
        import.meta.env.VITE_DATA_EXPORT === "true" &&
        import.meta.env.VITE_LEGAL_LIVE === "true"
      )
        return recover("terms");
      if (!response.ok) throw new AuthError("Account unavailable", "", response.status);
      profile = (await response.json()) as Schema["MyProfile"];
    }
    if (start !== generation || expected !== identity()) throw Error();
    if (typeof profile.id !== "string" || !profile.id || (expected && profile.id !== expected)) {
      await forget();
      throw new AuthError("Account changed", "", 401);
    }
    founder = info.founder === true;
    email = info.email ?? "";
    pending = nothing;
    checkPolicy(profile);
    set(token);
    return profile.id;
  });

async function forget() {
  generation++;
  if (import.meta.env.VITE_ORGANIZATIONS === "true") choose();
  clearSession();
  pending = nothing;
  founder = false;
  email = accepted = "";
  forgetPrefetched();
  const clearing = forgetCards();
  set("");
  await clearing;
}

/** Rejects, still signed in, when the session couldn't be ended: a reload would restore it. */
export async function signOut(): Promise<void> {
  if (hosted) await connection().signOut();
  else if (customerSignIn) {
    const client = await auth();
    await answer(client.signOut()).catch(signedOut);
  }
  await forget();
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && expires && expires - Date.now() < EARLY_MS) void renew();
});
