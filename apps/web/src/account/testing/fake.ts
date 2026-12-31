// Test page and Vitest only. No production entry imports this module.
import type { Services } from "../services";
import type { Organization, Role, Schema } from "../access";

export function fixture(mode: string, pickedRole?: Role) {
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
  const role =
    pickedRole ?? (mode === "editor" || mode === "viewer" || mode === "admin" ? mode : "owner");
  const org: Organization = {
    id: "lake",
    name: "Lake Studio",
    role,
    kind: mode === "personal" ? "personal" : "team",
    purgeAfter: null,
    maxLinkDays: ([7, 30, 90, 365] as const).find((n) => mode === "limit-" + String(n)) ?? 90,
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
    expiresAt = pickedRole ? "2027-01-06T14:35:00Z" : "2099-12-01T12:00:00Z";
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
    ownedTeams: 3,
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
  const controls = {
    state: "ready",
    fresh: mode !== "stale",
    notify: (_label: string) => {
      return;
    },
  };
  async function wait() {
    if (controls.state === "loading") await new Promise(() => undefined);
    if (controls.state === "error") throw Error();
  }

  let twoStep = !empty;
  const passkeys = empty ? [] : [{ id: "first", name: "Personal phone" }];
  const sessions = empty
    ? []
    : [
        { id: "one", current: true, name: "This browser" },
        { id: "two", current: false, name: "Tablet" },
      ];
  const policy = {
    company: "Lake Studio",
    requireTwoStep: false,
    requireCompany: false,
    recoveryReady: mode !== "no-recovery",
    directory: "Connected",
  };
  const settings = {
    recording: !empty,
    provider: { name: "Example AI", enabled: false },
    retention: null as null | 30 | 90 | 365,
  };
  let preparing = mode === "preparing";
  let ready = !empty;
  let grants = empty ? [] : [{ id: "one", name: "West garden", expiresAt }];
  function refreshExport() {
    preparing = false;
    ready = true;
  }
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
          twoStep,
          passkeys,
          sessions,
          policy,
        };
      },
      enroll: () =>
        Promise.resolve({
          secret: "EXAMPLEAEXAMPLEA",
          uri: "otpauth://totp/Teloverse:sky%40example.com?secret=EXAMPLEAEXAMPLEA&issuer=Teloverse",
          backupCodes: ["example-one", "example-two"],
        }),
      change: async (_, action) => {
        await wait();
        if (action.type === "enable") twoStep = true;
        if (action.type === "disable") twoStep = false;
        if (action.type === "removePasskey")
          passkeys.splice(
            passkeys.findIndex((p) => p.id === action.id),
            1,
          );
        if (action.type === "revokeSession")
          sessions.splice(
            sessions.findIndex((p) => p.id === action.id),
            1,
          );
        if (action.type === "addPasskey")
          passkeys.push({ id: String(next++), name: "New passkey" });
        if (action.type === "requireCompany") policy.requireCompany = action.enabled;
        if (action.type === "requireTwoStep") policy.requireTwoStep = action.enabled;
        if (action.type === "password") sessions.splice(1);
      },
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
          ...settings,
          ...(preparing
            ? { export: { state: "Preparing" as const, parts: [] } }
            : !ready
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
            grants,
            visits: empty ? [] : [{ id: "one", name: "West garden", at }],
          },
        };
      },
      change: async (_, action) => {
        await wait();
        if (action.type === "recording") settings.recording = action.enabled;
        if (action.type === "provider") settings.provider.enabled = action.enabled;
        if (action.type === "retention") settings.retention = action.days;
        if (action.type === "support")
          grants.push({
            id: String(next++),
            name: rows.find((r) => r.id === action.place)?.name ?? "All places",
            expiresAt,
          });
        if (action.type === "revoke") grants = grants.filter((g) => g.id !== action.id);
        if (action.type === "export") preparing = true;
        if (action.type === "delete") pending = "deletion";
      },
      download: async () => {
        await wait();
        controls.notify("Data export");
      },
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
      open: async (_, action) => {
        await wait();
        controls.notify(action.type === "invoice" ? "October 2026" : "Manage plan");
      },
    },
  };
  const orgs: Organization[] = [org, personal];
  if (["pending", "restore", "expired", "frozen", "non-owner"].includes(mode)) {
    orgs.push({
      ...org,
      id: "field",
      name: "Field Studio",
      purgeAfter: mode === "expired" ? "2000-01-01" : expiresAt,
      role: mode === "non-owner" ? "admin" : "owner",
      suspended: mode === "frozen",
    });
  }
  let selected = org;
  const invites = empty
    ? []
    : [{ id: "invite", email: "finn@example.com", role: "viewer", expiresAt }];
  const places = rows.map((row) => ({
    ...row,
    shares:
      empty || mode === "unshared"
        ? []
        : [
            {
              id: "one",
              role: "viewer",
              email: "river@example.com",
              expiresAt: null,
            },
            { id: "two", role: "viewer", email: null, expiresAt },
          ],
  }));
  const groups = new Map([[org.id, { members, invites }]]);
  function group(team: Organization): { members: typeof members; invites: typeof invites } {
    const existing = groups.get(team.id);
    if (existing) return existing;
    const created = { members: [{ ...profile, role: team.role, joinedAt: at }], invites: [] };
    groups.set(team.id, created);
    return created;
  }
  let next = 3;
  const fetch: typeof globalThis.fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, "https://example.com/");
    const path = url.pathname.replace("/api/v1", "");
    if (path.endsWith("/get-session"))
      return Response.json(
        { session: { id: "fake", token: "opaque" }, user: { id: "sky", email: profile.email } },
        { headers: { "set-auth-jwt": "e30.e30.example" } },
      );
    if (path === "/me") return Response.json({ ageConfirmed: true });
    const method = init?.method ?? "GET";
    if (method !== "GET") writes.push({ method, path });
    if (
      !controls.fresh &&
      (path.endsWith("/transfer") || (method === "DELETE" && path === "/organization"))
    )
      return new Response(null, { status: 403 });
    if (mode === "refused") return new Response(init?.body, { status: 404 });
    await wait();
    const id = new Headers(init?.headers).get("X-Organization");
    const team = orgs.find((o) => o.id === id) ?? selected;
    const { members, invites } = group(team);
    const data = (typeof init?.body === "string" ? JSON.parse(init.body) : {}) as Record<
      string,
      string
    >;
    if (method !== "GET") {
      if (path === "/organization/transfer") {
        const member = members.find((m) => m.id === data.personId);
        if (!member) return new Response(null, { status: 404 });
        member.role = "owner";
        team.role = "admin";
        if (members[0]) members[0].role = "admin";
      }
      if (path === "/organization" && method === "DELETE") {
        team.purgeAfter = expiresAt;
        selected = personal;
        return Response.json({ purgeAfter: expiresAt }, { status: 202 });
      }
      if (path === "/organization/cancel-deletion") team.purgeAfter = null;
      if (path === "/organization" && method === "PATCH") Object.assign(team, data);
      if (path === "/people/me") profile.name = data.name ?? "";
      if (path === "/organizations") {
        const created: Organization = {
          ...org,
          id: String(next++),
          name: data.name ?? "",
          role: "owner",
          kind: "team",
          purgeAfter: null,
        };
        orgs.push(created);
        return Response.json(created);
      }
      if (path === "/organization/leave") {
        orgs.splice(orgs.indexOf(team), 1);
        selected = personal;
      }
      if (path === "/invites")
        invites.push({
          id: String(next++),
          email: data.email ?? "",
          role: data.role ?? "viewer",
          expiresAt,
        });
      if (path.startsWith("/invites/") && method === "DELETE")
        invites.splice(
          invites.findIndex((i) => i.id === path.split("/")[2]),
          1,
        );
      if (path.startsWith("/memberships/")) {
        const m = members.find((m) => m.id === path.split("/")[2]);
        if (m && method === "DELETE") members.splice(members.indexOf(m), 1);
        else if (m) {
          m.role = data.role as Organization["role"];
          if (m.id === profile.id) team.role = m.role;
        }
      }
    }
    if (path === "/people/me") selected = team;
    if (team === org && !org.linksAllowed)
      for (const item of places) item.shares = item.shares.filter((s) => s.email !== null);
    if (members[0]) members[0].name = profile.name;
    const place = places.find((p) => p.id === path.split("/")[2]);
    if (place && path.endsWith("/links")) {
      const end = new Date(
        Date.parse("2026-12-30T14:35:00Z") + Number(data.days) * 86400000,
      ).toISOString();
      place.shares.push({ id: String(next++), role: "viewer", email: null, expiresAt: end });
      return Response.json({ token: "a".repeat(43), expiresAt: end });
    }
    if (place && path.endsWith("/shares")) {
      if (method === "POST")
        place.shares.push({
          id: String(next++),
          email: data.email ?? "",
          role: data.role ?? "viewer",
          expiresAt: null,
        });
      return Response.json(place.shares);
    }
    if (place && method === "DELETE")
      place.shares = place.shares.filter((s) => s.id !== path.split("/")[4]);
    if (path === "/shares/open")
      return Response.json({ sceneId: "garden", bearer: "preview", expiresAt });
    if (path === "/scenes/garden") return Response.json(rows[0]);
    if (method !== "GET") return Response.json(team);
    const results: Record<string, unknown> = {
      "/people/me": { ...profile, organization: team },
      "/entitlements": limits,
      "/organizations": empty ? [] : orgs,
      "/memberships": empty ? [] : members,
      "/invites": invites,
      "/scenes": empty || team !== org ? [] : rows,
      "/activity":
        empty || team !== org
          ? []
          : [
              {
                action: "invite.sent",
                actorId: "sky",
                targetId: "invite",
                detail: { role: "viewer" },
              },
              {
                action: "membership.joined",
                actorId: "jules",
                targetId: "jules",
                detail: { role: "editor" },
              },
              {
                action: "membership.role",
                actorId: "sky",
                targetId: "jules",
                detail: { role: "editor" },
              },
              { action: "organization.created", actorId: "sky", targetId: team.id, detail: {} },
            ].map((event, id) => ({ ...event, id, accountId: team.id, actorKind: "person", at })),
    };
    if (path === "/activity" || path === "/activity.csv") {
      const events = (results["/activity"] as Schema["ActivityRead"][]).filter(
        (row) =>
          [
            ["action", row.action],
            ["actor_id", row.actorId],
            ["target_id", row.targetId],
          ].every(
            ([key, value]) =>
              !key || !url.searchParams.has(key) || url.searchParams.get(key) === value,
          ) &&
          (!url.searchParams.has("since") || row.at >= (url.searchParams.get("since") ?? "")) &&
          (!url.searchParams.has("until") || row.at < (url.searchParams.get("until") ?? "")),
      );
      if (path.endsWith(".csv"))
        return new Response(
          events.map((e) => [e.at, e.action, e.actorId, e.targetId].join(",")).join("\n"),
        );
      return Response.json(events);
    }
    return Response.json(results[path] ?? {});
  };
  return { services, env, fetch, writes, controls, refreshExport };
}
