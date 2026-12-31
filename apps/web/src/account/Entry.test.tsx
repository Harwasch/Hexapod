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
it("keeps the selected tenant pinned across navigation", async () => {
  await open();
  const fetch = vi.fn(fixture("owner").fetch);
  vi.stubGlobal("fetch", fetch);
  click("Activity");
  await screen.findByText("Export CSV");
  for (const [, init] of fetch.mock.calls)
    expect(new Headers(init?.headers).get("X-Organization")).toBe("lake");
});
it("never follows external terms destinations", async () => {
  const fake = fixture("terms");
  fake.services.privacy!.pending = () =>
    Promise.resolve({ terms: [{ document: "Terms", version: "1", path: "//example.com" }] });
  Object.assign(runtime, { env: fake.env, services: fake.services });
  render(<AccountEntry {...props} />);
  await screen.findByText("Unavailable");
  expect(screen.queryByRole("link")).toBeNull();
});
it("requires confirmation before turning off all links", async () => {
  const fake = await open();
  click("Team");
  fireEvent.click(await screen.findByRole("switch", { name: "Allow links" }));
  expect(fake.writes).toHaveLength(0);
  fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
  expect(fake.writes).toHaveLength(0);
});
it("does not offer removing an independent recovery passkey behind enforced login", async () => {
  const fake = fixture("owner");
  const security = fake.services.security!;
  const read = security.read.bind(security);
  security.read = async (id) => {
    const data = await read(id);
    data.policy!.requireCompany = true;
    return data;
  };
  Object.assign(runtime, { env: fake.env, services: fake.services });
  vi.stubGlobal("fetch", fake.fetch);
  render(<AccountEntry {...props} />);
  fireEvent.click(await screen.findByRole("button", { name: "Account" }));
  await screen.findByText("sky@example.com");
  click("Security");
  await screen.findByText("Passkeys");
  expect(screen.queryByRole("button", { name: "Remove Personal phone" })).toBeNull();
});
it("drops stale member controls after a rejected concurrent change", async () => {
  await open();
  click("Team");
  await screen.findByText("Members");
  vi.stubGlobal("fetch", fixture("refused").fetch);
  click("Remove Jules Park");
  fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Remove" }));
  await screen.findByText("No longer available");
  expect(screen.queryByRole("button", { name: "Remove Jules Park" })).toBeNull();
});
it("keeps actions off when optional switches are disabled with adapters installed", async () => {
  const fake = fixture("terms");
  Object.assign(runtime, { env: { VITE_ORGANIZATIONS: "true" }, services: fake.services });
  vi.stubGlobal("fetch", fake.fetch);
  render(<AccountEntry {...props} />);
  click("Account");
  await screen.findByText("sky@example.com");
  expect(screen.queryByText(/Plan|Security|Privacy|New terms/)).toBeNull();
});
it("asks once for deletion with the impact and time", async () => {
  const fake = await open();
  const request = vi.spyOn(fake.services.privacy!, "change");
  click("Privacy");
  fireEvent.click(await screen.findByRole("button", { name: "Delete account" }));
  const question = screen.getByRole("alertdialog");
  expect(question).toHaveTextContent(/Personal places.*2099/);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole("button", { name: "Delete account" }));
  await waitFor(() => expect(request).toHaveBeenCalledWith("lake", { type: "delete" }));
});
it("uses a selected place and never writes an issued secret to the DOM", async () => {
  const fake = await open();
  click("Share place");
  await screen.findByLabelText("Email");
  fireEvent.change(screen.getByLabelText("Place"), { target: { value: "shed" } });
  fireEvent.change(await screen.findByLabelText("Expires"), {
    target: { value: "30" },
  });
  click("Create link");
  await screen.findByText("Copy link");
  expect(fake.writes).toEqual([{ method: "POST", path: "/places/shed/links" }]);
  expect(document.body.innerHTML).not.toContain("a".repeat(43));
  expect(location.hash).toBe("");
});
it("retains a redeemed link offline without replaying it on reconnect", async () => {
  const fake = fixture("owner");
  Object.assign(runtime, { env: fake.env });
  vi.stubGlobal("fetch", fake.fetch);
  history.replaceState(null, "", "/#link/" + "z".repeat(43));
  window.dispatchEvent(new Event("hashchange"));
  render(<AccountEntry {...props} />);
  click("Open place");
  await screen.findByText("West garden");
  const online = vi.spyOn(navigator, "onLine", "get");
  try {
    online.mockReturnValue(false);
    fireEvent(window, new Event("offline"));
    await screen.findByText("Offline");
    online.mockReturnValue(true);
    fireEvent(window, new Event("online"));
    await screen.findByText("West garden");
    expect(fake.writes).toEqual([{ method: "POST", path: "/shares/open" }]);
  } finally {
    online.mockRestore();
    click("Close");
  }
});

it.each(["admin", "personal", "suspended"])(
  "withholds team lifecycle actions from %s",
  async (mode) => {
    await open(mode);
    click("Team");
    await screen.findByText("Members");
    expect(screen.queryByText("Transfer")).toBeNull();
    expect(screen.queryByText("Delete organization")).toBeNull();
  },
);
it("transfers to another current member atomically after confirmation", async () => {
  const fake = await open();
  const request = vi.fn(fake.fetch);
  vi.stubGlobal("fetch", request);
  click("Team");
  const owner = await screen.findByLabelText("New owner");
  expect(within(owner).queryByText("Sky Lane")).toBeNull();
  fireEvent.change(owner, { target: { value: "jules" } });
  click("Transfer");
  const dialog = within(screen.getByRole("alertdialog"));
  expect(dialog.getByText(/Jules Park becomes Owner/)).toBeInTheDocument();
  expect(dialog.getByText(/become Admin/)).toBeInTheDocument();
  expect(fake.writes).toHaveLength(0);
  fireEvent.click(dialog.getByRole("button", { name: "Transfer" }));
  await waitFor(() =>
    expect(fake.writes).toEqual([{ path: "/organization/transfer", method: "POST" }]),
  );
  expect(request).toHaveBeenCalledWith(
    "/api/v1/organization/transfer",
    expect.objectContaining({ body: JSON.stringify({ personId: "jules" }) }),
  );
  await waitFor(() => expect(screen.queryByText("Delete organization")).toBeNull());
});
it.each(["Delete organization", "Transfer"])(
  "requires sign-in and never retries %s automatically on 403",
  async (label) => {
    const fake = await open();
    const send = vi.fn(fake.fetch);
    vi.stubGlobal("fetch", send);
    click("Team");
    await screen.findByText("Members");
    if (label === "Transfer")
      fireEvent.change(screen.getByLabelText("New owner"), { target: { value: "jules" } });
    click(label);
    const dialog = within(screen.getByRole("alertdialog"));
    if (label === "Delete organization") expect(dialog.getByText(/7 days/)).toBeInTheDocument();
    send.mockResolvedValueOnce(new Response(null, { status: 403 }));
    fireEvent.click(dialog.getByRole("button", { name: label }));
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(props.signIn).toHaveBeenCalledTimes(1));
    expect(send.mock.calls.filter(([, init]) => init?.method !== "GET")).toHaveLength(1);
  },
);
it("deletes only the confirmed organization and drops its selection", async () => {
  const fake = await open();
  click("Team");
  fireEvent.click(await screen.findByRole("button", { name: "Delete organization" }));
  expect(fake.writes).toHaveLength(0);
  fireEvent.click(
    within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete organization" }),
  );
  await waitFor(() => expect(fake.writes).toEqual([{ method: "DELETE", path: "/organization" }]));
  await waitFor(() => expect(props.changed).toHaveBeenCalledTimes(1));
});
it("isolates pending teams and cancels only in the pending owner's organization", async () => {
  const fake = await open("pending");
  const send = vi.fn(fake.fetch);
  vi.stubGlobal("fetch", send);
  click("Lake Studio Owner");
  await screen.findByText("Field Studio");
  expect(screen.queryByRole("button", { name: /Field Studio/ })).toBeNull();
  click("Cancel deletion");
  expect(fake.writes).toHaveLength(0);
  click("Restore");
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(
      "/api/v1/organization/cancel-deletion",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Organization": "field", Authorization: "Bearer person" },
      }),
    ),
  );
});
it.each(["expired", "non-owner", "frozen"])(
  "does not select or restore a pending %s membership",
  async (mode) => {
    await open(mode);
    click("Lake Studio Owner");
    await screen.findByText("Personal");
    expect(screen.queryByRole("button", { name: /Field Studio|Cancel deletion/ })).toBeNull();
  },
);
it("asks before shortening current links", async () => {
  const fake = await open();
  click("Team");
  fireEvent.change(await screen.findByLabelText("Maximum link duration"), {
    target: { value: "30" },
  });
  expect(fake.writes).toHaveLength(0);
  click("Shorten");
  await waitFor(() => expect(fake.writes).toEqual([{ method: "PATCH", path: "/organization" }]));
});
it.each([7, 30, 90, 365])("limits link choices to %i days", async (max) => {
  const fake = await open("limit-" + String(max));
  const send = vi.fn(fake.fetch);
  vi.stubGlobal("fetch", send);
  click("Share place");
  const durations = await screen.findByLabelText("Expires");
  expect(durations).toHaveValue("7");
  expect(
    within(durations)
      .getAllByRole("option")
      .map((o) => o.textContent),
  ).toEqual([7, 30, 90, 365].filter((n) => n <= max).map((n) => String(n) + " days"));
  fireEvent.change(durations, { target: { value: String(max) } });
  click("Create link");
  expect(await screen.findByText("Copy link")).toHaveClass("tv-main");
  expect(screen.getByText("Share")).not.toHaveClass("tv-main");
  expect(send).toHaveBeenCalledWith(
    "/api/v1/places/garden/links",
    expect.objectContaining({ body: JSON.stringify({ days: max }) }),
  );
});
it("permits an admin to grant support while retaining owner-only retention", async () => {
  const fake = await open("admin");
  const change = vi.spyOn(fake.services.privacy!, "change");
  click("Privacy");
  fireEvent.click(await screen.findByRole("button", { name: "Grant" }));
  expect(screen.queryByText("Retention")).toBeNull();
  expect(change).not.toHaveBeenCalled();
  click("Confirm");
  await waitFor(() =>
    expect(change).toHaveBeenCalledWith("lake", { type: "support", place: null, hours: 24 }),
  );
});
it("keeps sign out after the settings links in reading and keyboard order", async () => {
  await open();
  expect(
    screen.getByRole("navigation").compareDocumentPosition(screen.getByText("Sign out")) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});
it("names the actor and target in the summary and only expands real detail", async () => {
  await open();
  click("Activity");
  const summary = await screen.findByText("Sky Lane invited finn@example.com");
  expect(summary.closest("summary")).not.toBeNull();
  fireEvent.click(summary);
  expect(within(summary.closest("details")!).getByText(/Role.*Viewer/)).toBeInTheDocument();
  expect(screen.getByText("Sky Lane created Lake Studio").closest("details")).toBeNull();
});
it("uses the provider name supplied with consent", async () => {
  const fake = await open();
  const privacy = fake.services.privacy!;
  const read = privacy.read.bind(privacy);
  privacy.read = async (id) => ({
    ...(await read(id)),
    provider: { name: "Field Computing", enabled: true },
  });
  click("Privacy");
  expect(await screen.findByRole("switch", { name: "Field Computing" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  expect(screen.queryByText("Example AI")).toBeNull();
});
it("keeps setup local and requires saved backup codes to finish enrollment", async () => {
  const fake = await open("empty");
  const change = vi.spyOn(fake.services.security!, "change");
  const copy = vi.fn(() => Promise.resolve());
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", { value: { writeText: copy }, configurable: true });
  try {
    click("Security");
    fireEvent.click(await screen.findByText("Set up"));
    const qr = await screen.findByRole("img", { name: "Authenticator QR code" });
    expect(qr.tagName).toBe("svg");
    expect(qr.querySelector("path")).not.toBeNull();
    expect(qr.outerHTML).not.toContain("otpauth:");
    expect(fake.writes).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("App code"), { target: { value: "123456" } });
    click("Verify");
    const saved = await screen.findByRole("checkbox", { name: "I saved my codes" });
    expect(screen.queryByText("Setup key")).toBeNull();
    expect(screen.getByRole("button", { name: "Done" })).toBeDisabled();
    click("Copy");
    await waitFor(() => expect(copy).toHaveBeenCalledWith("example-one\nexample-two"));
    fireEvent.click(saved);
    click("Done");
    await screen.findByText("On");
    expect(change).toHaveBeenCalledWith("lake", { type: "enable", code: "123456" });
    expect(screen.queryByText(/example-one/)).toBeNull();
  } finally {
    if (original) Object.defineProperty(navigator, "clipboard", original);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});
it("never reveals recovery codes when authenticator verification fails", async () => {
  const fake = await open("empty");
  vi.spyOn(fake.services.security!, "change").mockRejectedValueOnce(new Error("refused"));
  click("Security");
  fireEvent.click(await screen.findByText("Set up"));
  fireEvent.change(await screen.findByLabelText("App code"), { target: { value: "654321" } });
  click("Verify");
  await screen.findByText("Couldn’t complete");
  expect(screen.queryByText("Backup codes")).toBeNull();
  expect(document.body.textContent).not.toContain("example-one");
  expect(screen.getByLabelText("App code")).toBeInTheDocument();
});
it("keeps pending deletion unavailable after a failed restore", async () => {
  const fake = await open("pending");
  click("Lake Studio Owner");
  fireEvent.click(await screen.findByText("Cancel deletion"));
  const send = vi.fn(fake.fetch);
  send.mockResolvedValueOnce(new Response(null, { status: 404 }));
  vi.stubGlobal("fetch", send);
  click("Restore");
  await screen.findByText("No longer available");
  await screen.findByText("Field Studio");
  expect(screen.queryByRole("button", { name: /Field Studio/ })).toBeNull();
  expect(props.changed).not.toHaveBeenCalled();
});
