// Test page and Vitest only. No production entry imports this module.
import type { Services } from "../services";
import type { Organization, Schema } from "../access";

export function fixture(mode: string) {
  const env = {
    VITE_ORGANIZATIONS: "true",
    VITE_AUTH_SELF_HOSTED: "true",
    VITE_DATA_EXPORT: "true",
    VITE_LEGAL_LIVE: "true",
    VITE_SSO: "true",
    VITE_SCIM: "true",
    VITE_BILLING: "test",
  };
  const empty = mode === "empty";
  const role = mode === "editor" || mode === "viewer" || mode === "admin" ? mode : "owner";
  const org: Organization = {
    id: "lake",
    name: "Lake Studio",
    role,
    kind: "team",
    linksAllowed: mode !== "no-links",
    suspended: mode === "suspended",
    plan: "Studio",
  };
  const personal: Organization = {
    ...org,
    id: "sky",
    name: "Personal",
    kind: "personal",
    role: "owner",
  };
  const at = "2026-10-18T14:35:00Z",
    expiresAt = "2099-12-01T12:00:00Z";
  const profile = {
    id: "sky",
    name: "Sky Lane",
    email: "sky@example.com",
    photoKey: null,
    createdAt: at,
    organization: org,
  };
  const members: Schema["OrganizationMember"][] = [
    { ...profile, role, joinedAt: at },
    {
      ...profile,
      id: "jules",
      name: "Jules Park",
      email: "jules@example.com",
      role: "editor",
      joinedAt: at,
    },
  ];
  if (role !== "owner" || mode === "owners")
    members.push({
      ...profile,
      id: "ari",
      name: "Ari Hill",
      email: "ari@example.com",
      role: "owner",
      joinedAt: at,
    });
  const limits: Schema["Entitlements"] = {
    plan: "Studio",
    activityLog: true,
    sso: true,
    seats: 8,
    storageBytes: 100000000000,
    dailyBuilds: 10,
    dailyScans: 30,
    places: 40,
  };
  const rows = [
    { id: "garden", name: "West garden", version: 1, createdAt: at },
    { id: "shed", name: "Workshop", version: 2, createdAt: at },
  ];
  const writes: { method: string; path: string }[] = [];
  let pending = mode;
  const controls = { state: "ready" };
  async function wait() {
    if (controls.state === "loading") await new Promise(() => undefined);
    if (controls.state === "error") throw Error();
  }
  const done = () => wait();
  const services: Services = {
    security: {
      challenge: () => Promise.resolve(pending === "challenge"),
      verify: async () => {
        await wait();
        pending = "";
      },
      read: async () => {
        await wait();
        return {
          twoStep: !empty,
          passkeys: empty ? [] : [{ id: "first", name: "Personal phone" }],
          sessions: empty
            ? []
            : [
                { id: "one", current: true, name: "This browser" },
                { id: "two", current: false, name: "Tablet" },
              ],
          policy: {
            company: "Lake Studio",
            requireTwoStep: false,
            requireCompany: false,
            recoveryReady: mode !== "no-recovery",
            directory: "Connected",
          },
        };
      },
      enroll: () =>
        Promise.resolve({ secret: "EXAMPLE", backupCodes: ["example-one", "example-two"] }),
      change: done,
    },
    privacy: {
      pending: () =>
        Promise.resolve({
          ...(pending === "deletion" ? { deletionAt: expiresAt } : {}),
          terms:
            pending === "terms"
              ? [
                  { document: "Terms", version: "2", path: "/terms" },
                  { document: "Privacy", version: "3", path: "/privacy" },
                ]
              : [],
        }),
      cancel: async () => {
        await wait();
        pending = "";
      },
      agree: async () => {
        await wait();
        pending = "";
      },
      read: async () => {
        await wait();
        return {
          recording: !empty,
          provider: { name: "Example AI", enabled: false },
          retention: null,
          ...(empty
            ? {}
            : { export: { state: "Ready" as const, parts: ["one", "two"], expiresAt } }),
          deletion:
            mode === "blocked"
              ? undefined
              : {
                  eraseAt: expiresAt,
                  items: [
                    "Sign-in and profile",
                    "Personal places",
                    "Photos and recordings",
                    "Models and files",
                  ],
                },
          support: {
            places: rows,
            grants: empty ? [] : [{ id: "one", name: "West garden", expiresAt }],
            visits: empty ? [] : [{ id: "one", name: "West garden", at }],
          },
        };
      },
      change: done,
      download: done,
    },
    plan: {
      read: async () => {
        await wait();
        return {
          status: mode === "late" ? "Past due" : "Active",
          graceEnds: mode === "late" ? expiresAt : undefined,
          usage: { seats: 3, places: 9, storageBytes: 82000000000, dailyBuilds: 5, dailyScans: 6 },
          offers: [],
          portal: !empty,
          invoices: empty ? [] : [{ id: "one", name: "October 2026" }],
        };
      },
      open: done,
    },
  };
  const fetch: typeof globalThis.fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    const path = url.pathname.replace("/api/v1", "");
    if (path.endsWith("/get-session"))
      return Response.json(
        { session: { id: "fake", token: "opaque" }, user: { id: "sky", email: profile.email } },
        { headers: { "set-auth-jwt": "e30.e30.example" } },
      );
    if (path === "/me") return Response.json({ ageConfirmed: true });
    const method = init?.method ?? "GET";
    if (method !== "GET") writes.push({ method, path });
    if (mode === "refused") return new Response(init?.body, { status: 404 });
    await wait();
    const team = new Headers(init?.headers).get("X-Organization") === "sky" ? personal : org;
    if (path.endsWith("/links")) return Response.json({ token: "a".repeat(43), expiresAt });
    if (path.endsWith("/shares"))
      return Response.json(
        empty || mode === "unshared"
          ? []
          : [
              { id: "one", role: "viewer", email: "river@example.com" },
              { id: "two", role: "viewer", email: null, expiresAt },
            ],
      );
    if (path === "/shares/open")
      return Response.json({ sceneId: "garden", bearer: "preview", expiresAt });
    if (path === "/scenes/garden") return Response.json(rows[0]);
    if (method !== "GET") return Response.json(org);
    const data: Record<string, unknown> = {
      "/people/me": { ...profile, organization: team },
      "/entitlements": limits,
      "/organizations": empty ? [] : [org, personal],
      "/memberships": empty ? [] : members,
      "/invites": empty
        ? []
        : [{ id: "invite", email: "finn@example.com", role: "viewer", expiresAt }],
      "/scenes": empty ? [] : rows,
      "/activity": empty
        ? []
        : ["invite.sent", "membership.joined", "share.granted", "organization.created"].map(
            (action, id) => ({
              id,
              action,
              accountId: team.id,
              actorKind: "person",
              at,
              detail: {},
            }),
          ),
    };
    return Response.json(data[path] ?? {});
  };
  return { services, env, fetch, writes, controls };
}
