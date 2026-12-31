import { render, screen, fireEvent } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});
async function show(reauth = false) {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_AUTH_SELF_HOSTED", "true");
  const { SignIn } = await import("../scene/SignIn");
  render(<SignIn retry={vi.fn()} reauthenticate={reauth} />);
}
it("keeps disabled providers and staff token login out of hosted sign-in", async () => {
  await show();
  expect(screen.queryByText(/Google|Apple|Use token/)).toBeNull();
  expect(screen.getByText("Use passkey")).toBeVisible();
});
it("keeps fresh proof on this page", async () => {
  vi.stubEnv("VITE_AUTH_SOCIAL", "google,apple");
  await show(true);
  expect(screen.queryByText(/Google|Apple|Use phone|Use token/)).toBeNull();
  fireEvent.click(screen.getByText("Use password"));
  expect(screen.queryByText("Create account")).toBeNull();
});
it("opens only the configured social methods", async () => {
  vi.stubEnv("VITE_AUTH_SOCIAL", "apple");
  await show();
  expect(screen.getByText("Continue with Apple")).toBeVisible();
  expect(screen.queryByText(/Google/)).toBeNull();
});
