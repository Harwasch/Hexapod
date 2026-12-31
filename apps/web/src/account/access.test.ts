import { describe, expect, it } from "vitest";
import { access, canManage, features, type Organization } from "./access";

const org: Organization = {
  id: "one",
  name: "Lake",
  plan: "standard",
  kind: "team",
  role: "owner",
  linksAllowed: true,
  maxLinkDays: 90,
  purgeAfter: null,
  suspended: false,
};
const limits = { activityLog: true, sso: true };
describe("account capabilities", () => {
  it.each([
    ["owner", true, true, true],
    ["admin", true, true, false],
    ["editor", false, true, false],
    ["viewer", false, false, false],
    ["unknown", false, false, false],
  ] as const)("restricts %s", (role, manager, editor, owner) => {
    const allowed = access({ ...org, role: role as Organization["role"] }, limits);
    expect(allowed.team).toBe(manager);
    expect(allowed.activity).toBe(manager);
    expect(allowed.plan).toBe(manager);
    expect(allowed.share).toBe(editor);
    expect(allowed.links).toBe(editor);
    expect(allowed.retention).toBe(owner);
    expect(allowed.company).toBe(owner);
    expect(allowed.configure).toBe(owner);
    expect(canManage(allowed, "owner", 2)).toBe(owner);
    expect(canManage(allowed, "editor", 1)).toBe(manager);
    expect(canManage(allowed, "owner", 1)).toBe(false);
    expect(allowed.roles.includes("owner")).toBe(owner);
  });
  it("keeps suspended teams read only", () => {
    const allowed = access({ ...org, suspended: true }, limits);
    expect(
      allowed.write ||
        allowed.links ||
        allowed.configure ||
        allowed.retention ||
        allowed.company ||
        canManage(allowed, "viewer", 1) ||
        allowed.roles.length,
    ).toBeFalsy();
  });
  it("respects settings and entitlements", () => {
    const allowed = access({ ...org, linksAllowed: false }, { activityLog: false, sso: false });
    expect(allowed.links || allowed.company || allowed.activity).toBe(false);
  });
  it("requires both configured services and switches", () => {
    const available = { security: true, privacy: true, plan: true };
    const on = {
      VITE_ORGANIZATIONS: "true",
      VITE_AUTH_SELF_HOSTED: "true",
      VITE_DATA_EXPORT: "true",
      VITE_BILLING: "test",
      VITE_LEGAL_LIVE: "true",
      VITE_SSO: "true",
      VITE_SCIM: "true",
    };
    for (const env of [{}, { ...on, VITE_ORGANIZATIONS: "false" }])
      expect(Object.values(features(env, available)).some(Boolean)).toBe(false);
    for (const env of [on, { ...on, VITE_BILLING: "live" }])
      expect(Object.values(features(env, available)).every(Boolean)).toBe(true);
    expect(features(on, {})).toEqual({
      organizations: true,
      security: false,
      privacy: false,
      plan: false,
      legal: false,
      sso: false,
      scim: false,
    });
    expect(features({ VITE_ORGANIZATIONS: "true", VITE_BILLING: "true" }, available)).toEqual(
      features(on, {}),
    );
  });
});
