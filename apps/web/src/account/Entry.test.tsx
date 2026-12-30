import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { beforeEach, afterEach, it, expect, vi } from "vitest";
import { AccountEntry } from "./index";
import { runtime } from "./runtime";
import { fixture } from "./testing/fake";

vi.mock("../scene/account", () => ({
  customerToken: () => "person",
  accountReady: () => undefined,
  customerSignIn: true,
  accountEmail: () => "sky@example.com",
  ownsFounder: () => false,
  signOut: vi.fn(),
  onAccountChange: () => () => undefined,
}));
const props = { signIn: vi.fn(), changed: vi.fn() };
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const saved = { ...runtime };
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
});
afterEach(() => {
  Object.assign(runtime, saved);
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
it("defaults to today's menu and makes no account requests", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<AccountEntry {...props} />);
  click("Account");
  expect(screen.getByText("Delete account")).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});
async function open(mode = "owner", services = true) {
  const fake = fixture(mode);
  Object.assign(runtime, { env: fake.env, services: services ? fake.services : {} });
  vi.stubGlobal("fetch", fake.fetch);
  render(<AccountEntry {...props} />);
  fireEvent.click(await screen.findByRole("button", { name: "Account" }));
  await screen.findByText("sky@example.com");
  return fake;
}
it("hides services that have no adapter", async () => {
  await open("owner", false);
  expect(screen.queryByText(/Plan|Security|Privacy/)).toBeNull();
});
it.each(["viewer", "editor"])("does not offer team or billing to %s", async (role) => {
  await open(role);
  expect(screen.queryByText(/Team|Plan|Activity/)).toBeNull();
  expect(!!screen.queryByText("Share place")).toBe(role === "editor");
  click("Privacy");
  await screen.findByText("Recording");
  expect(screen.queryByText(/Retention|Support access/)).toBeNull();
});
it("prevents an admin assigning owner or editing an owner", async () => {
  await open("admin");
  click("Team");
  await screen.findByText("Members");
  expect(screen.queryByRole("option", { name: "Owner" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Remove Ari/ })).toBeNull();
  expect(screen.queryByText("Allow links")).toBeNull();
});
it("does not let the last owner leave or change their own role", async () => {
  await open();
  click("Team");
  await screen.findByText("Members");
  expect(screen.queryByText("Leave team")).toBeNull();
  expect(screen.queryByLabelText("Role for Sky Lane")).toBeNull();
});
it("requires confirmation before removal and suppresses concurrent submits", async () => {
  const fake = await open();
  click("Team");
  await screen.findByText("Members");
  click("Remove Jules Park");
  expect(fake.writes).toHaveLength(0);
  const confirm = within(screen.getByRole("alertdialog")).getByRole("button", { name: "Remove" });
  fireEvent.click(confirm);
  fireEvent.click(confirm);
  await waitFor(() => expect(fake.writes).toHaveLength(1));
  expect(fake.writes[0]).toMatchObject({ method: "DELETE" });
});
it("keeps the suspended workspace read only", async () => {
  await open("suspended");
  expect(screen.queryByText(/Save|Share place/)).toBeNull();
  click("Team");
  await screen.findByText("Members");
  expect(screen.queryByText(/Invite$|Resend|Remove|Revoke|Leave team/)).toBeNull();
  click("Plan");
  await screen.findByText("Storage");
  expect(screen.queryByText(/Manage|Choose/)).toBeNull();
});
it("disallows link creation by policy and offers only place roles", async () => {
  await open("no-links");
  click("Share place");
  await screen.findByLabelText("Email");
  expect(screen.queryByText("Create link")).toBeNull();
  expect(
    within(screen.getByLabelText("Role"))
      .getAllByRole("option")
      .map((o) => o.textContent),
  ).toEqual(["Viewer", "Editor"]);
});
it("requires an explicit accept and never renders an invitation or server error", async () => {
  const fake = fixture("refused");
  Object.assign(runtime, { env: fake.env });
  vi.stubGlobal("fetch", fake.fetch);
  const secret = "z".repeat(43);
  location.hash = "invite/" + secret;
  window.dispatchEvent(new Event("hashchange"));
  render(<AccountEntry {...props} />);
  await screen.findByText("Accept invite");
  expect(location.hash).toBe("");
  expect(fake.writes).toHaveLength(0);
  click("Accept");
  await screen.findByRole("alert");
  expect(document.body.textContent).not.toContain(secret);
  expect(props.changed).not.toHaveBeenCalled();
  click("Close");
});
it("requires recovery before company login", async () => {
  await open("no-recovery");
  click("Security");
  await screen.findByText("Passkeys");
  expect(screen.queryByRole("switch", { name: "Require company login" })).toBeNull();
});
it("hides deletion while a team still needs a successor", async () => {
  await open("blocked");
  click("Privacy");
  await screen.findByText("Recording");
  expect(screen.queryByText("Delete account")).toBeNull();
});
it("hides unconfigured offers, flags usage at 80 percent", async () => {
  await open();
  click("Plan");
  await screen.findByText("Storage");
  expect(screen.queryByText("Choose")).toBeNull();
  expect(screen.getByText("82% used")).toBeInTheDocument();
});
it.each(["deletion", "terms"])("requires %s before settings", async (mode) => {
  const fake = fixture(mode);
  Object.assign(runtime, { env: fake.env, services: fake.services });
  vi.stubGlobal("fetch", fake.fetch);
  render(<AccountEntry {...props} />);
  await screen.findByRole("heading", {
    name: mode === "deletion" ? "Cancel deletion" : "New terms",
  });
  expect(screen.queryByText("Account")).toBeNull();
  expect(screen.queryByLabelText("Close")).toBeNull();
});
