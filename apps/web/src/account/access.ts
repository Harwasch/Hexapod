import type { components } from "@twin/contracts";
export type Schema = components["schemas"];
export type Organization = Schema["OrganizationRead"];
export type Role = Organization["role"];
export type Access = ReturnType<typeof access>;

export function access(
  org: Organization,
  limits: Pick<Schema["Entitlements"], "activityLog" | "sso">,
) {
  const owner = org.role === "owner";
  const team = owner || org.role === "admin";
  const write = org.suspended === false && (team || org.role === "editor" || org.role === "viewer");
  const share = write && (team || org.role === "editor");
  const configure = write && owner;
  const roles: Role[] = write && team ? ["viewer", "editor", "admin"] : [];
  if (configure) roles.push("owner");
  return {
    team,
    activity: team && limits.activityLog === true,
    plan: team,
    share,
    links: share && org.linksAllowed === true,
    write,
    configure,
    roles,
    retention: configure,
    company: configure && limits.sso === true,
  };
}

export function canManage(allowed: Access, role: Role, owners: number) {
  return allowed.roles.includes(role) && (role !== "owner" || owners > 1);
}

export function features(
  env: Record<string, unknown>,
  available: { security?: boolean; privacy?: boolean; plan?: boolean },
) {
  const organizations = env.VITE_ORGANIZATIONS === "true";
  const security = organizations && !!available.security && env.VITE_AUTH_SELF_HOSTED === "true";
  const privacy = organizations && !!available.privacy && env.VITE_DATA_EXPORT === "true";
  return {
    organizations,
    security,
    privacy,
    plan:
      organizations &&
      !!available.plan &&
      (env.VITE_BILLING === "test" || env.VITE_BILLING === "live"),
    legal: privacy && env.VITE_LEGAL_LIVE === "true",
    sso: security && env.VITE_SSO === "true",
    scim: security && env.VITE_SCIM === "true",
  };
}
