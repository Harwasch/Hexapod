import type * as Hosted from "./hosted";
import { act, render, screen, fireEvent } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { fixture } from "./testing/fake";
import { AccountEntry } from "./index";
import { runtime } from "./runtime";

const session = vi.hoisted(() => ({ key: "first", notify: (): void => undefined }));
vi.mock("../scene/account", () => ({
  customerToken: () => session.key,
  customerSignIn: true,
  accountReady: () => undefined,
  onAccountChange: (fn: () => void) => {
    session.notify = fn;
    return () => undefined;
  },
  accountEmail: () => "sky@example.com",
  ownsFounder: () => false,
  signOut: vi.fn(),
}));
vi.mock("./hosted", async (original) => ({
  ...(await original<typeof Hosted>()),
  hosted: true,
}));

it("dismisses a pending team confirmation on bearer renewal", async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  const fake = fixture("owner");
  Object.assign(runtime, { env: fake.env, services: fake.services });
  vi.stubGlobal("fetch", fake.fetch);
  render(<AccountEntry signIn={vi.fn()} changed={vi.fn()} />);
  const click = async (name: string) =>
    fireEvent.click(await screen.findByRole("button", { name }));
  await click("Account");
  await click("Team");
  await click("Remove Jules Park");
  expect(screen.getByRole("alertdialog")).toBeVisible();
  act(() => {
    session.key = "second";
    session.notify();
  });
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(fake.writes).toHaveLength(0);
  vi.unstubAllGlobals();
});
