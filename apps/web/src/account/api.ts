import { selected, resumeSelection } from "./selection";
import { accountReady, customerToken } from "../scene/account";
import type { Schema, Role } from "./access";

const base = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1";
const valid = /^[A-Za-z0-9_-]{43}$/;
export function receive() {
  const match = /^#(invite|share|link)(?:[/=]|$)/.exec(location.hash);
  if (!match) return null;
  const value = location.hash.slice(match[0].length);
  const url = new URL(location.href);
  url.hash = "";
  history.replaceState(history.state, "", url);
  return { kind: match[1], token: valid.test(value) ? value : "" };
}

export class CodeRequired extends Error {
  constructor(readonly verify: (otp: string) => Promise<void>) {
    super("Sign in again");
  }
}

export class Refused extends Error {
  declare code?: string;
  constructor(readonly status: number) {
    super("Request refused");
  }
}

export class MailFailure extends Refused {
  constructor(readonly notice: string) {
    super(409);
  }
}
async function request(
  path: string,
  headers: Record<string, string>,
  method = "GET",
  body?: object,
) {
  const response = await fetch(base + path, {
    headers: body ? { ...headers, "Content-Type": "application/json" } : headers,
    method,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    credentials: "omit",
    referrerPolicy: "no-referrer",
    redirect: "error",
    signal: AbortSignal.timeout(30000),
  });
  if (
    import.meta.env.VITE_ORGANIZATIONS === "true" &&
    response.status === 404 &&
    selected() &&
    headers["X-Organization"] === selected() &&
    headers.Authorization === "Bearer " + customerToken()
  )
    await resumeSelection(customerToken());
  if (
    import.meta.env.VITE_ORGANIZATIONS === "true" &&
    import.meta.env.VITE_AUTH_SELF_HOSTED !== "true" &&
    response.status === 403
  ) {
    const problem = (await response.json().catch(() => null)) as { code?: string } | null;
    const error = new Refused(403);
    if (problem?.code) error.code = problem.code;
    throw error;
  }
  if (import.meta.env.VITE_ORGANIZATIONS === "true" && response.status === 409) {
    const problem = (await response
      .clone()
      .json()
      .catch(() => null)) as { code?: string } | null;
    if (problem?.code === "shared_organization") {
      const error = new Refused(409);
      error.code = problem.code;
      throw error;
    }
  }
  if (
    response.status === 409 &&
    method === "POST" &&
    (path.startsWith("/invites") || path.endsWith("/shares"))
  ) {
    const problem = (await response.json().catch(() => null)) as { code?: string } | null;
    if (problem?.code === "delivery_refused") throw new MailFailure("Email not sent");
    if (problem?.code === "delivery_unknown") throw new MailFailure("Email unconfirmed");
  }
  if (!response.ok && !(path === "/me" && method === "DELETE" && response.status === 409))
    throw new Refused(response.status);
  return response;
}

function labelled(query: string) {
  const params = new URLSearchParams(query);
  params.set("labels", "true");
  return "?" + params.toString();
}

function segment(id: string) {
  if (!/^[a-zA-Z0-9_-]+$/.test(id)) throw new Refused(404);
  return id;
}

/** Pin both the sign-in and the selected tenant, including across asynchronous refresh. */
export function client(session: string, org?: string) {
  if (import.meta.env.VITE_ORGANIZATIONS === "true") org ??= selected();
  let proof: { action: Schema["EmailCode"]["action"]; value: string } | undefined;
  function check() {
    if (!session || customerToken() !== session) throw new Refused(401);
  }
  async function protectedAction(
    path: string,
    headers: Record<string, string>,
    method: string,
    body?: object,
  ) {
    const action =
      path === "/organizations"
        ? "new_team"
        : path === "/organization/transfer"
          ? "transfer"
          : path === "/organization" && method === "DELETE"
            ? "delete_team"
            : path.startsWith("/memberships/") || path === "/organization/leave"
              ? "member_change"
              : path === "/me" ||
                  (path === "/privacy" && body && "type" in body && body.type === "delete")
                ? "delete_account"
                : undefined;
    if (!action) return request(path, headers, method, body);
    const current = proof?.action === action ? proof : undefined;
    try {
      const response = await request(
        path,
        current ? { ...headers, "X-Sign-In-Proof": current.value } : headers,
        method,
        body,
      );
      if (response.ok && current === proof) proof = undefined;
      return response;
    } catch (error) {
      if (!(error instanceof Refused) || error.code !== "fresh_sign_in") throw error;
      check();
      throw new CodeRequired(async (otp) => {
        check();
        const result = await request("/me/verify", headers, "POST", { otp, action });
        const answer = (await result.json()) as Schema["SignInProof"];
        check();
        if (!answer.proof) throw Error();
        proof = { action, value: answer.proof };
      });
    }
  }
  async function call<T = void>(
    path: string,
    method = "GET",
    body?: object,
    tenant = org,
  ): Promise<T> {
    await accountReady();
    check();
    const headers: Record<string, string> = { Authorization: "Bearer " + session };
    if (tenant) headers["X-Organization"] = tenant;
    const response =
      import.meta.env.VITE_ORGANIZATIONS === "true" &&
      import.meta.env.VITE_AUTH_SELF_HOSTED !== "true" &&
      method !== "GET"
        ? await protectedAction(path, headers, method, body)
        : await request(path, headers, method, body);
    const value: unknown =
      response.status === 204
        ? undefined
        : path.startsWith("/activity.csv") || path.startsWith("/privacy/export/")
          ? await response.blob()
          : await response.json();
    check();
    return value as T;
  }
  const shares = (place: string) => "/places/" + segment(place) + "/shares";
  return {
    pending: () => call<Schema["PendingPrivacy"]>("/privacy/pending"),
    privacy: () => call<Schema["PrivacyRead"]>("/privacy"),
    choice: (value: object) => call("/privacy", "POST", value),
    cancelPersonalDeletion: () => call("/privacy/cancel", "POST"),
    agree: (terms: Schema["Document"][]) =>
      call("/privacy/agree", "POST", { terms, surface: "web" }),
    archive: (part: string) => call<Blob>("/privacy/export/" + segment(part)),
    async profile() {
      const profile = await call<Schema["MyProfile"]>("/people/me");
      if (profile.organization.purgeAfter || (org && org !== profile.organization.id))
        throw new Refused(404);
      return profile;
    },
    async deletePerson(home: string, teams?: Schema["DeletePerson"]["teams"]) {
      if (!home) throw new Refused(404);
      const result = await call<Schema["DecisionsRequired"] | { purgeAfter: string }>(
        "/me",
        "DELETE",
        teams ? { teams } : undefined,
        home,
      );
      if ("purgeAfter" in result && Number.isFinite(Date.parse(result.purgeAfter))) return null;
      if (
        "code" in result &&
        result.code === "ownership_required" &&
        Array.isArray(result.teams) &&
        result.teams.length &&
        result.teams.every(
          (t) =>
            t.organizationId &&
            typeof t.name === "string" &&
            Array.isArray(t.members) &&
            t.members.every((m) => m.personId && typeof m.name === "string"),
        )
      )
        return result.teams;
      throw new Refused(409);
    },
    billing: () => call<Schema["BillingRead"]>("/billing"),
    openBilling: (body: Schema["OpenBilling"]) =>
      call<Schema["Destination"]>("/billing/open", "POST", body),
    rename: (name: string) => call("/people/me", "PATCH", { name }),
    organizations: () => call<Schema["OrganizationRead"][]>("/organizations"),
    create: (name: string) => call<Schema["OrganizationRead"]>("/organizations", "POST", { name }),
    configure: (body: Schema["OrganizationUpdate"]) => call("/organization", "PATCH", body),
    transfer: (personId: string) =>
      call<Schema["OrganizationRead"]>("/organization/transfer", "POST", { personId }),
    deleteOrganization: () => call<Schema["OrganizationDeletion"]>("/organization", "DELETE"),
    cancelDeletion: (id: string) =>
      call<Schema["OrganizationRead"]>("/organization/cancel-deletion", "POST", undefined, id),
    leave: () => call("/organization/leave", "POST"),
    limits: () => call<Schema["Entitlements"]>("/entitlements"),
    members: () => call<Schema["OrganizationMember"][]>("/memberships"),
    role: (id: string, role: Role) => call("/memberships/" + segment(id), "PATCH", { role }),
    remove: (id: string) => call("/memberships/" + segment(id), "DELETE"),
    invites: () => call<Schema["OrganizationInviteRead"][]>("/invites"),
    invite: (email: string, role: Role) => call("/invites", "POST", { email, role }),
    resend: (id: string) => call("/invites/" + segment(id) + "/resend", "POST"),
    revoke: (id: string) => call("/invites/" + segment(id), "DELETE"),
    accept: (token: string) =>
      call<Schema["OrganizationRead"]>("/invites/accept", "POST", { token }),
    async places() {
      return (await call<Schema["SceneRead"][]>("/scenes")).filter(
        (p) => !p.deletedAt && !p.mergedInto,
      );
    },
    shares: (place: string) => call<Schema["PlaceShareRead"][]>(shares(place)),
    share: (place: string, email: string, role: "viewer" | "editor") =>
      call(shares(place), "POST", { email, role }),
    link: (place: string, days: Schema["OrganizationRead"]["maxLinkDays"]) =>
      call<Schema["IssuedShareLink"]>("/places/" + segment(place) + "/links", "POST", {
        days,
      }),
    unshare: (place: string, id: string) => call(shares(place) + "/" + segment(id), "DELETE"),
    async activity(query: string) {
      const rows = await call<Schema["ActivityRead"][]>("/activity" + labelled(query));
      if (rows.some((row) => row.accountId !== org)) throw new Refused(404);
      return rows;
    },
    csv: (query: string) => call<Blob>("/activity.csv" + labelled(query)),
  };
}
export type Client = ReturnType<typeof client>;

export function shareUrl(token: string) {
  if (!valid.test(token)) throw new Refused(404);
  return location.origin + "/scene.html#link/" + token;
}

/** No general-purpose authenticated fetch escapes a redeemed link. */
export async function shared(token: string) {
  if (!valid.test(token)) throw new Refused(404);
  const response = await request("/shares/open", {}, "POST", { token });
  const { sceneId, expiresAt, bearer } = (await response.json()) as Schema["SharedSession"];
  const path = "/scenes/" + segment(sceneId);
  function check() {
    if (!bearer || !(Date.parse(expiresAt) > Date.now())) throw new Refused(404);
  }
  check();
  async function read(suffix: string) {
    check();
    return request(path + suffix, { Authorization: "Bearer " + bearer });
  }
  return {
    expiresAt,
    async scene() {
      const data = (await (await read("")).json()) as Schema["SceneRead"];
      check();
      if (data.id !== sceneId) throw new Refused(404);
      return data;
    },
    async thumbnail(version: number) {
      const blob = await (await read("/thumbnail/" + segment(String(version)))).blob();
      check();
      return blob;
    },
  };
}
