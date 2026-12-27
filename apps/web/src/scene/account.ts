/** Customer sign-in with Neon Auth (email code). Loaded only when someone signs in.
 *
 * The API accepts the session's short-lived JWT (15 min) as a bearer. It lives in memory
 * only, refreshed before it expires: nothing long-lived is kept in localStorage. */

const authUrl = import.meta.env.VITE_NEON_AUTH_URL?.trim() ?? "";
export const customerSignIn = authUrl !== "";

type Client = Awaited<ReturnType<typeof load>>;
let client: Promise<Client> | undefined;
let jwt = "";
/** A session that still owes the sign-up age check: held back from API calls. */
let pending = { token: "", minAge: 0 };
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

async function me(
  token: string,
  init?: RequestInit,
): Promise<{ ageConfirmed: boolean; minAge: number }> {
  const response = await fetch(meUrl + (init ? "/age" : ""), {
    ...init,
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
  });
  if (!response.ok) throw Error("Account unavailable");
  return (await response.json()) as { ageConfirmed: boolean; minAge: number };
}

/** Picks up a session from an earlier visit. Resolves true when signed in. A session
 * whose age check is still open is held in `pending` until confirmAge. */
export async function restore(): Promise<boolean> {
  if (!customerSignIn) return false;
  const { data } = await (await auth()).getSession();
  const token = data?.session?.token ?? "";
  if (token && !jwt) {
    const account = await me(token).catch(() => null);
    if (account && !account.ageConfirmed) {
      pending = { token, minAge: account.minAge };
      set("");
      refresh = window.setTimeout(() => void restore(), 10 * 60_000);
      return false;
    }
  }
  pending = { token: "", minAge: 0 };
  set(token);
  return jwt !== "";
}

/** The age a new customer must confirm before anything else, or 0 when none is owed. */
export function ageNeeded(): number {
  return pending.token ? pending.minAge : 0;
}

/** The answer to the sign-up age check. No signs out: the account reaches nothing. */
export async function confirmAge(yes: boolean): Promise<void> {
  const token = pending.token;
  if (!yes) return signOut();
  await me(token, { method: "POST", body: JSON.stringify({ confirmed: true }) });
  pending = { token: "", minAge: 0 };
  set(token);
}

// Email OTP is on in Neon Auth, but its client types don't list the plugin's methods,
// so these call its two routes directly through the client (same cookies and headers).
async function post(path: string, body: Record<string, string>): Promise<void> {
  const { error } = await (await auth()).$fetch(path, { method: "POST", body });
  if (error) throw Error(error.message ?? "Sign-in failed");
}

export function sendCode(email: string): Promise<void> {
  return post("/email-otp/send-verification-otp", { email, type: "sign-in" });
}

export async function verifyCode(email: string, otp: string): Promise<void> {
  await post("/sign-in/email-otp", { email, otp });
  if (!(await restore()) && !ageNeeded()) throw Error("Not signed in");
}

export async function signOut(): Promise<void> {
  pending = { token: "", minAge: 0 };
  set("");
  if (client) await (await client).signOut();
}
