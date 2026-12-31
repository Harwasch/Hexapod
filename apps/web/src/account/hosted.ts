import type { Schema } from "./access";
import { hostedSignIn } from "./signIn";
import type { Security } from "./services";

export const hosted =
  import.meta.env.VITE_ORGANIZATIONS === "true" && import.meta.env.VITE_AUTH_SELF_HOSTED === "true";
let person = "";
let active = false;
let recovery: Schema["MyProfile"] | undefined;
export const requiredSignIn = () => recovery;
export function checkPolicy(profile: Schema["MyProfile"]) {
  if (hosted && (profile.missingPolicy || (!person && connection().connection()))) {
    recovery = profile;
    return true;
  }
  return false;
}
export function dismissPolicy() {
  recovery = undefined;
}
let install: ((jwt: string, expected: string) => Promise<string>) | undefined;

export function bindSession(callback: NonNullable<typeof install>) {
  install = callback;
}
export function clearSession() {
  dismissPolicy();
  person = "";
  active = false;
}
export const identity = () => person;
export const challenging = () => active;

export function connection(org = "", password?: string) {
  const expected = person;
  let pending = false;
  return hostedSignIn(
    {
      person: expected,
      org,
      awaitingAge: () => pending,
      ...(password ? { password: () => Promise.resolve(password) } : {}),
      async restore(jwt) {
        if (!install || person !== expected) throw Error();
        const id = await install(jwt, expected);
        if (id) person = id;
        else pending = true;
        active = false;
        return id;
      },
      async reauthenticate() {
        const { verifyAgain } = await import("./Reauthenticate");
        await verifyAgain();
        if (!person || person !== expected) throw Error();
        return person;
      },
    },
    true,
  );
}
export async function authenticate(email: string, proof: { password: string } | { otp: string }) {
  active =
    (await connection().signIn("otp" in proof ? "email-otp" : "email", { email, ...proof })) ===
    "challenge";
}
function scoped(org: string, password?: string) {
  if (!hosted || !person || !org) throw Error();
  return connection(org, password).security;
}
export const security: Security = {
  challenge: () => connection().challenge.required(),
  verify: (code, backup) => connection().challenge.verify(backup ? "backup" : "totp", code),
  read: (org) => scoped(org).read(),
  enroll: (org, password) => scoped(org ?? "", password).enroll(),
  async change(org, action) {
    const api = scoped(org, action.type === "disable" ? action.password : undefined);
    if (action.type === "addPasskey") return api.addPasskey();
    if (action.type === "disable") return api.change({ type: "disable" });
    return api.change(action);
  },
  async link(org, provider, unlink) {
    const service = scoped(org);
    if (unlink) return service.unlink(provider);
    const entry = companyProviders().find((p) => p.id === provider);
    return service.link(provider, entry?.origin);
  },
};
export function companyProviders() {
  if (!hosted || import.meta.env.VITE_SSO !== "true") return [];
  try {
    const values = JSON.parse(String(import.meta.env.VITE_COMPANY_LOGINS ?? "[]")) as {
      id: string;
      origin: string;
      name: string;
    }[];
    return values.filter(
      (p) =>
        typeof p.id === "string" &&
        /^[a-zA-Z0-9_-]+$/.test(p.id) &&
        typeof p.name === "string" &&
        p.name &&
        new URL(p.origin).origin === p.origin &&
        p.origin.startsWith("https://"),
    );
  } catch {
    return [];
  }
}

export function socialProvider(provider: "google" | "apple") {
  return (
    hosted &&
    String(import.meta.env.VITE_AUTH_SOCIAL ?? "")
      .split(",")
      .includes(provider)
  );
}
