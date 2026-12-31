import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
  localStorage.clear();
  sessionStorage.clear();
});

const key = "twin.settings.v1";
function seed(value: string) {
  for (const storage of [localStorage, sessionStorage])
    storage.setItem(
      key,
      JSON.stringify({ version: 3, state: { writeToken: value, units: "imperial" } }),
    );
}
it("preserves legacy settings while disabled", async () => {
  seed("sample");
  const { useSettings } = await import("@/state/settings");
  expect(useSettings.getState().writeToken).toBe("sample");
  expect(localStorage.getItem(key)).toContain("sample");
});

it("removes the legacy credential before hydration and refuses new writes", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  seed("sample");
  const { useSettings } = await import("@/state/settings");
  expect(useSettings.getState().units).toBe("imperial");
  expect(useSettings.getState().writeToken).toBe("");
  useSettings.getState().set({ writeToken: "sample" });
  expect(useSettings.getState().writeToken).toBe("");
  for (const storage of [localStorage, sessionStorage])
    expect(storage.getItem(key)).not.toContain("sample");
  useSettings.getState().set({ writeToken: "hex_browser_example" });
  expect(useSettings.getState().writeToken).toBe("hex_browser_example");
});

it("hides token login even for a saved link", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  vi.stubEnv("VITE_NEON_AUTH_URL", "/auth");
  window.history.replaceState(null, "", "/?token");
  const { SignIn } = await import("@/scene/SignIn");
  render(<SignIn retry={vi.fn()} />);
  expect(screen.queryByLabelText("Write token")).toBeNull();
  expect(document.querySelector(".sign-by-token")).toBeNull();
  expect(screen.queryByText("Use token")).toBeNull();
  expect(screen.getByText("Use password")).toBeVisible();
  expect(screen.queryByText("Use email code")).toBeNull();
  window.history.replaceState(null, "", "/");
});

it("asks for a reason and only offers authorized operations", async () => {
  const { StaffConsole } = await import("./StaffConsole");
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  seed("sample");
  const send = vi.fn((url: string, init: RequestInit) => {
    expect(init.redirect).toBe("error");
    expect(init.cache).toBe("no-store");
    if (url.endsWith("get-session"))
      return Response.json({ session: { token: "test.session.proof" } });
    if (url.endsWith("/staff/session")) {
      expect(init.credentials).toBe("omit");
      expect(new Headers(init.headers).get("Authorization")).toBe("Bearer test.session.proof");
      expect(JSON.parse(init.body as string)).toEqual({ reason: "support" });
      return Response.json({
        role: "support",
        personId: "a",
        actions: ["find", "customer", "visit", "requests", "reports", "resend"],
      });
    }
    return Response.json({ twoFactorRedirect: true });
  });
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => Promise.resolve(send(url, init)));
  render(<StaffConsole />);
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "staff@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "example" } });
  expect(screen.getByLabelText("Reason")).toBeRequired();
  fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "support" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  fireEvent.change(await screen.findByLabelText("App code"), { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Verify" }));
  expect(await screen.findByRole("button", { name: "Reports" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Staff" })).toBeNull();
  expect(screen.queryByText("Write token")).toBeNull();
  for (const storage of [localStorage, sessionStorage])
    expect(JSON.stringify(storage)).not.toContain("test.session.proof");
  expect(send).toHaveBeenCalledTimes(4);
});

it("removes every upload and measurement token form", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  const { WriteTokenField } = await import("@/features/captures/WriteTokenField");
  render(<WriteTokenField onSaved={vi.fn()} />);
  expect(screen.queryByTestId("write-token-form")).toBeNull();
});

it("hides the settings prompt", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  const { useUi } = await import("@/state/ui");
  const { SettingsSheet } = await import("@/features/settings/SettingsSheet");
  const { GlassTooltipProvider } = await import("@twin/ui");
  useUi.setState({ settingsOpen: true, writeTokenPrompt: true });
  render(
    <GlassTooltipProvider>
      <SettingsSheet />
    </GlassTooltipProvider>,
  );
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(screen.queryByTestId("settings-write-token")).toBeNull();
  expect(document.querySelector('input[type="password"]')).toBeNull();
});

it("keeps the staff session out of persisted settings", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  const { useSettings } = await import("@/state/settings");
  useSettings.setState({ writeToken: "sample" });
  expect(localStorage.getItem(key)).not.toContain("sample");
  seed("sample");
  await useSettings.persist.rehydrate();
  expect(useSettings.getState().writeToken).toBe("");
});

it("loads only the staff console when enabled", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  const draw = vi.fn();
  const legacy = vi.fn(() => ({ AdminApp: () => null }));
  const staff = vi.fn(() => ({ StaffConsole: () => null }));
  vi.doMock("react-dom/client", () => ({ createRoot: () => ({ render: draw }) }));
  vi.doMock("./AdminApp", legacy);
  vi.doMock("./StaffConsole", staff);
  try {
    await import("./main");
    await vi.waitFor(() => expect(draw).toHaveBeenCalledOnce());
    expect(staff).toHaveBeenCalledOnce();
    expect(legacy).not.toHaveBeenCalled();
  } finally {
    vi.doUnmock("react-dom/client");
    vi.doUnmock("./AdminApp");
    vi.doUnmock("./StaffConsole");
    root.remove();
  }
});

it("retires the worlds session manager prompt and stored key in staff mode", async () => {
  vi.stubEnv("VITE_STAFF_LOGIN", "true");
  const key = "hexapod.worlds.session-token";
  sessionStorage.setItem(key, "sample");
  await import("@/state/browserAccess");
  expect(sessionStorage.getItem(key)).toBeNull();
  const { getApiToken, setApiToken } = await import("@/worlds/core/storage");
  setApiToken("sample");
  expect(getApiToken()).toBe("");
  expect(sessionStorage.getItem(key)).toBeNull();
  const { NEEDS_TOKEN } = await import("@/lib/changeDrape");
  expect(NEEDS_TOKEN).not.toMatch(/token/i);
});
