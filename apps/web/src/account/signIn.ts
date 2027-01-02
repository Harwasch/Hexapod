import { checkedChallenge, googleTrip } from "./returnTrip";
/** Optional transport for the account screens. The scene owns the in-memory
 * bearer, /me age check and challenge UI. Never persist either credential. */
interface Binding {
  person: string;
  org: string;
  /** Install the bearer only after /me and /people/me succeed. */
  restore(jwt: string): Promise<string>;
  reauthenticate(): Promise<string>;
  password?(): Promise<string>;
  awaitingAge?(): boolean;
}
type Change =
  | { type: "enable"; code: string }
  | { type: "disable" }
  | { type: "email"; email: string }
  | { type: "password"; password: string; next: string }
  | { type: "removePasskey" | "revokeSession"; id: string }
  | { type: "requireCompany" | "requireTwoStep"; enabled: boolean };

function check(value: unknown): asserts value {
  if (!value) throw Error("Sign-in unavailable");
}
function record(value: unknown): Record<string, unknown> {
  check(typeof value === "object" && value !== null && !Array.isArray(value));
  return value as Record<string, unknown>;
}
function str(value: unknown) {
  check(typeof value === "string" && value.length);
  return value;
}
function bool(value: unknown) {
  check(typeof value === "boolean");
  return value;
}
function list(value: unknown) {
  check(Array.isArray(value));
  return (value as unknown[]).map(record);
}
function item(entry: Record<string, unknown>) {
  check(!("token" in entry));
  return { id: str(entry.id), name: str(entry.name) };
}
const SOCIAL: Record<string, string> = {
  google: "https://accounts.google.com",
  apple: "https://appleid.apple.com",
};
function enabled(provider: string) {
  return (
    Object.hasOwn(SOCIAL, provider) ||
    (import.meta.env.VITE_SSO === "true" && /^[a-zA-Z0-9_-]+$/.test(provider))
  );
}
/** Ways in the person can disconnect. */
function connections(value: unknown) {
  check(Array.isArray(value));
  return (value as unknown[]).map(str).filter(enabled);
}
function securityState(value: unknown, b: Binding) {
  const data = record(value);
  check(data.person === b.person && data.org === b.org);
  const p = data.policy === undefined ? undefined : record(data.policy);
  return {
    twoStep: bool(data.twoStep),
    ...(data.missing ? { missing: str(data.missing) } : {}),
    ...(import.meta.env.VITE_SSO === "true" && data.provider
      ? { provider: str(data.provider) }
      : {}),
    ...(data.connections === undefined ? {} : { connections: connections(data.connections) }),
    passkeys: list(data.passkeys).map((k) => ({ ...item(k), removable: bool(k.removable) })),
    sessions: list(data.sessions).map((s) => ({ ...item(s), current: bool(s.current) })),
    ...(p
      ? {
          policy: {
            requireTwoStep: bool(p.requireTwoStep),
            requireCompany: bool(p.requireCompany),
            recoveryReady: bool(p.recoveryReady),
            ...(import.meta.env.VITE_SSO === "true" &&
            typeof p.unlinkedMembers === "number" &&
            Number.isSafeInteger(p.unlinkedMembers) &&
            p.unlinkedMembers >= 0
              ? { unlinkedMembers: p.unlinkedMembers }
              : {}),
            ...(import.meta.env.VITE_SSO === "true" && p.company !== undefined
              ? { company: str(p.company) }
              : {}),
            ...(import.meta.env.VITE_SCIM === "true" && p.directory !== undefined
              ? { directory: str(p.directory) }
              : {}),
          },
        }
      : {}),
  };
}
async function credential(options: unknown, register: boolean) {
  const value = record(options);
  const key = register
    ? await navigator.credentials.create({
        publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(
          value as unknown as PublicKeyCredentialCreationOptionsJSON,
        ),
      })
    : await navigator.credentials.get({
        publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(
          value as unknown as PublicKeyCredentialRequestOptionsJSON,
        ),
      });
  check(key instanceof PublicKeyCredential);
  return key.toJSON();
}

export function hostedSignIn(binding: Binding, on: true): ReturnType<typeof transport>;
export function hostedSignIn(
  binding: Binding,
  on?: boolean,
): ReturnType<typeof transport> | undefined;
export function hostedSignIn(
  binding: Binding,
  on = import.meta.env.VITE_ORGANIZATIONS === "true" &&
    import.meta.env.VITE_AUTH_SELF_HOSTED === "true",
) {
  return on ? transport(binding) : undefined;
}

function transport(binding: Binding) {
  const b = { ...binding };
  async function request(
    path: string,
    body?: unknown,
    scoped = false,
    retry = true,
  ): Promise<unknown> {
    const r = await fetch("/auth/" + path, {
      method: body === undefined ? "GET" : "POST",
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(scoped ? { "X-Organization": b.org, "X-Person": b.person } : {}),
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    const data: unknown = r.status === 204 ? undefined : await r.json();
    if (scoped && retry && r.status === 401 && record(data).code === "FRESH_SIGN_IN") {
      check((await b.reauthenticate()) === b.person);
      return request(path, body, true, false);
    }
    if (path === "get-session" && r.status === 401) return null;
    if (!r.ok && record(data).code === "EMAIL_NOT_VERIFIED") throw new Error("EMAIL_NOT_VERIFIED");
    check(r.ok);
    if (path === "challenge") checkedChallenge(record(data).required === true);
    return data;
  }
  async function resume() {
    const value = await request("get-session");
    if (value === null) return false;
    const result = record(value);
    const jwt = str(record(result.session).token);
    check(jwt.split(".").length === 3);
    const person = await b.restore(jwt).catch(async (error: unknown) => {
      if (!(error && typeof error === "object" && "status" in error && error.status === 503))
        throw error;
      await new Promise((resolve) => setTimeout(resolve, 15_000));
      return b.restore(jwt);
    });
    if (!person && !b.person && b.awaitingAge?.()) return true;
    check(person && (!b.person || person === b.person));
    return true;
  }
  async function restore() {
    check(await resume());
  }
  async function password() {
    return b.password ? { password: await b.password() } : {};
  }
  async function link(provider: string, trustedOrigin?: string) {
    check(enabled(provider));
    const destination = SOCIAL[provider] ?? trustedOrigin;
    check(destination);
    const data = record(await request("security", { type: "link", provider }, true));
    const url = new URL(str(data.url));
    check(
      url.protocol === "https:" && url.origin === destination && !url.username && !url.password,
    );
    location.assign(url.href);
  }
  async function sendCode(email: string) {
    await request("email-otp/send-verification-otp", { email, type: "sign-in" });
  }
  return {
    restore,
    resume,
    // The hint only offers a choice. An explicit action after sign-in starts
    // another provider proof, with the destination supplied by trusted settings.
    connection() {
      const providers = new URLSearchParams(location.search).getAll("connect");
      const provider = providers[0] ?? "";
      if (providers.length !== 1 || !enabled(provider)) return undefined;
      return {
        provider,
        send: sendCode,
        finish: (trustedOrigin?: string) => link(provider, trustedOrigin),
      };
    },
    async signIn(
      method: "email" | "email-otp",
      input: { email: string; password?: string; otp?: string },
    ) {
      const response = record(await request("sign-in/" + method, input));
      if (response.twoFactorRedirect === true) return "challenge";
      await restore();
      return "signed-in";
    },
    async sendVerification(email: string) {
      await request("email-otp/send-verification-otp", { email, type: "email-verification" });
    },
    async register(email: string, password: string, name: string, send = true) {
      await request("sign-up/email", { email, password, name });
      if (send)
        await request("email-otp/send-verification-otp", { email, type: "email-verification" });
    },
    async verifyAddress(email: string, otp: string) {
      await request("email-otp/verify-email", { email, otp });
    },
    async requestPasswordReset(email: string) {
      await request("email-otp/request-password-reset", { email });
    },
    async resetPassword(email: string, otp: string, password: string) {
      await request("email-otp/reset-password", { email, otp, password });
    },
    async company(providerId: string, trustedOrigin: string) {
      check(import.meta.env.VITE_SSO === "true");
      const data = record(
        await request("sign-in/sso", { providerId, callbackURL: location.origin + "/scene.html" }),
      );
      const url = new URL(str(data.url));
      check(
        url.protocol === "https:" && url.origin === trustedOrigin && !url.username && !url.password,
      );
      location.assign(url.href);
    },
    sendCode,
    async passkey() {
      const response = await credential(
        await request("passkey/generate-authenticate-options"),
        false,
      );
      await request("passkey/verify-authentication", { response });
      await restore();
    },
    async signOut() {
      await request("sign-out", {});
    },
    async social(provider: "google" | "apple") {
      const callback = new URL("/scene.html", location.origin);
      const save = provider === "google" ? googleTrip(callback) : undefined;
      const reply = record(
        await request("sign-in/social", {
          provider,
          callbackURL: callback.href,
          disableRedirect: true,
        }),
      );
      const url = new URL(str(reply.url));
      check(url.origin === SOCIAL[provider] && !url.username && !url.password);
      save?.();
      location.assign(url.href);
    },
    challenge: {
      async required() {
        return bool(record(await request("challenge")).required);
      },
      async verify(method: "totp" | "backup", code: string) {
        await request("two-factor/verify-" + (method === "totp" ? "totp" : "backup-code"), {
          code,
        });
        await restore();
      },
    },
    security: {
      link,
      async unlink(provider: string) {
        check(enabled(provider));
        check((await request("security", { type: "unlink", provider }, true)) === undefined);
      },
      async read() {
        return securityState(await request("security", undefined, true), b);
      },
      async enroll() {
        const data = record(await request("security/two-step/enroll", await password(), true));
        check(Array.isArray(data.backupCodes) && data.backupCodes.length);
        const secret = str(data.secret);
        const uri = new URL(str(data.uri));
        check(
          uri.protocol === "otpauth:" &&
            uri.hostname === "totp" &&
            uri.searchParams.getAll("secret").length === 1 &&
            uri.searchParams.get("secret") === secret,
        );
        return { secret, uri: uri.href, backupCodes: (data.backupCodes as unknown[]).map(str) };
      },
      async change(change: Change) {
        if (change.type === "requireCompany") check(import.meta.env.VITE_SSO === "true");
        check(
          (await request(
            "security",
            change.type === "disable" ? { ...change, ...(await password()) } : change,
            true,
          )) === undefined,
        );
        if (["password", "enable", "disable"].includes(change.type)) await restore();
      },
      async addPasskey() {
        const response = await credential(
          await request("passkey/generate-register-options", undefined, true),
          true,
        );
        await request("passkey/verify-registration", { response }, true, false);
      },
    },
  };
}
