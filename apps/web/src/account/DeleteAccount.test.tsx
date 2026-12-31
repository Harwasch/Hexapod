import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DeleteAccount } from "./DeleteAccount";
import { Refused } from "./api";
import { Page } from "./Controls";
import type { Workspace } from "./Organization";

vi.mock("../scene/account", () => ({ ownsFounder: () => false }));
afterEach(cleanup);

function open() {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  const deletePerson = vi.fn();
  const workspace = {
    profile: { homeOrganizationId: "home" },
    api: { deletePerson },
  } as unknown as Workspace;
  const signIn = vi.fn();
  render(
    <Page heading="Account">{() => <DeleteAccount workspace={workspace} signIn={signIn} />}</Page>,
  );
  return { deletePerson, signIn };
}
const click = (label: string) => fireEvent.click(screen.getByRole("button", { name: label }));
const decision = {
  organizationId: "team",
  name: "Studio",
  members: [{ personId: "a", name: "Alex", email: "alex@example.com", role: "editor" }],
};
it("does not submit an inferred successor and discards decisions when membership changes", async () => {
  const { deletePerson } = open();
  deletePerson
    .mockResolvedValueOnce([decision])
    .mockResolvedValueOnce([{ ...decision, members: [{ personId: "b", name: "Bo" }] }]);
  click("Delete account");
  fireEvent.click(screen.getByRole("alertdialog").querySelectorAll("button")[1]!);
  const picker = await screen.findByRole("combobox");
  expect(picker).toHaveValue("");
  fireEvent.change(picker, { target: { value: "a" } });
  click("Continue");
  expect(deletePerson).toHaveBeenCalledTimes(1);
  click("Delete account");
  expect(await screen.findByRole("option", { name: "Bo" })).toBeVisible();
  expect(deletePerson).toHaveBeenLastCalledWith("home", [
    { organizationId: "team", action: "transfer", personId: "a" },
  ]);
  expect(screen.getByRole("combobox")).toHaveValue("");
});
it("offers fresh sign-in and never replays deletion automatically", async () => {
  const { deletePerson, signIn } = open();
  deletePerson.mockRejectedValueOnce(new Refused(401));
  click("Delete account");
  fireEvent.click(screen.getByRole("alertdialog").querySelectorAll("button")[1]!);
  fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
  expect(signIn).toHaveBeenCalledTimes(1);
  expect(deletePerson).toHaveBeenCalledTimes(1);
});

it("does not submit an inferred successor when a new member joins during confirmation", async () => {
  const { deletePerson } = open();
  deletePerson
    .mockResolvedValueOnce([decision])
    .mockResolvedValueOnce([
      { ...decision, members: [...decision.members, { personId: "b", name: "Bo" }] },
    ]);
  click("Delete account");
  fireEvent.click(screen.getByRole("alertdialog").querySelectorAll("button")[1]!);
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "a" } });
  click("Continue");
  click("Delete account");
  expect(await screen.findByRole("option", { name: "Bo" })).toBeVisible();
  expect(screen.getByRole("combobox")).toHaveValue("");
});
