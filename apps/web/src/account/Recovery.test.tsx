import { render, screen, waitForElementToBeRemoved } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Recovery } from "./Recovery";
import type { Security } from "./services";
import type { Schema } from "./access";
const profile = { id: "a", organization: { id: "org", role: "owner" } } as Schema["MyProfile"];
it.each(["two_step_required", "company_login_required"])(
  "limits recovery to %s",
  async (missing) => {
    HTMLDialogElement.prototype.showModal = function () {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function () {
      this.open = false;
    };
    const read = vi.fn(() =>
      Promise.resolve({
        missing,
        provider: "acme",
        passkeys: [],
        sessions: [],
        twoStep: false,
      }),
    );
    const service = { read, link: vi.fn() } as unknown as Security;
    render(
      <Recovery
        profile={{ ...profile, missingPolicy: missing }}
        service={service}
        close={vi.fn()}
      />,
    );
    await waitForElementToBeRemoved(() => screen.queryByText("Loading"));
    expect(read).toHaveBeenCalledWith("org");
    expect(screen.queryByText("Change email")).toBeNull();
    expect(screen.queryByText("Link Google")).toBeNull();
    expect(!!screen.queryByText("Set up")).toBe(missing === "two_step_required");
    expect(!!screen.queryByText("Add passkey")).toBe(missing === "two_step_required");
  },
);
