import { choose } from "./selection";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AccountEntry } from "./index";
import { runtime } from "./runtime";
import { fixture } from "./testing/fake";
import { accountHeaders, sceneHeaders, setPlaceKey } from "../scene/api";
import { pairing } from "../scene/pairing";
import { sendCode } from "../scene/account";

vi.mock("../scene/account", () => ({
  customerToken: () => "person",
  accountReady: () => undefined,
  customerSignIn: true,
  accountEmail: () => "member",
  ownsFounder: () => false,
  signOut: vi.fn(),
  sendCode: vi.fn(),
  onAccountChange: () => () => undefined,
}));

const saved = { ...runtime };
beforeEach(() => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  Object.assign(runtime, { env: { VITE_ORGANIZATIONS: "true" }, services: {} });
});
afterEach(() => {
  Object.assign(runtime, saved);
  sessionStorage.clear();
  choose();
  setPlaceKey("");
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const click = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));

async function open(challenge = false) {
  const changed = vi.fn();
  const f = fixture("owner");
  const attempts: string[] = [];
  const proof = crypto.randomUUID();
  const codes = [422, 403, 429, 503, 200];
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/people/me")) {
      const p = await f.fetch(path, init);
      return Response.json({ ...((await p.json()) as object), homeOrganizationId: "sky" });
    }
    if (path.endsWith("/me/verify")) {
      expect(JSON.parse(init?.body as string)).toMatchObject({ action: "new_team", otp: "123456" });
      const status = codes.shift() ?? 503;
      return Response.json(status === 200 ? { proof } : { code: "too_many_attempts" }, { status });
    }
    if (challenge && path.endsWith("/organizations") && init?.method === "POST") {
      attempts.push(init.body as string);
      if (new Headers(init.headers).get("X-Sign-In-Proof") !== proof)
        return Response.json({ code: "fresh_sign_in" }, { status: 403 });
    }
    if (path.endsWith("/places/pairing")) return Response.json({ placeId: "place" });
    if (path.endsWith("/me") && init?.method === "DELETE")
      return Response.json(
        {
          code: "ownership_required",
          teams: [
            {
              organizationId: "lake",
              name: "Studio",
              members: [{ personId: "other", name: "Member" }],
            },
          ],
        },
        { status: 409 },
      );
    return f.fetch(path, init);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<AccountEntry changed={changed} signIn={vi.fn()} />);
  click("Account");
  await screen.findByText("sky@example.com");
  return { changed, attempts, fetcher, proof };
}

it("offers the home deletion decisions with Teams alone", async () => {
  await open();
  click("Delete account");
  fireEvent.click(
    within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete account" }),
  );
  expect(await screen.findByRole("option", { name: "Member" })).toBeVisible();
  expect(screen.getByRole("option", { name: "Delete team" })).toBeVisible();
});

async function create() {
  click(/Lake Studio/);
  await screen.findByText("New team");
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Workshop" } });
  click("Create");
}

it("keeps an action through code errors and continues once with an in-memory proof", async () => {
  const { changed, attempts, proof } = await open(true);
  await create();
  await screen.findByLabelText("Code");
  expect(sendCode).toHaveBeenCalledOnce();
  for (const message of [
    "Wrong code",
    "Too many attempts",
    "Limit reached",
    "Service unavailable",
    "",
  ]) {
    fireEvent.change(screen.getByLabelText("Code"), { target: { value: "123456" } });
    click("Verify");
    if (message) await screen.findByText(message);
    if (message === "Too many attempts") {
      click("Resend");
      await waitFor(() => expect(sendCode).toHaveBeenCalledTimes(2));
    }
  }
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(attempts).toEqual(Array(2).fill(JSON.stringify({ name: "Workshop" })));
  expect(JSON.stringify([sessionStorage, localStorage])).not.toContain(proof);
});

it("pins scene and pairing requests to the selection and leaves place keys alone", async () => {
  const { changed, fetcher } = await open();
  await create();
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(accountHeaders()["X-Organization"]).toBe("3");
  await pairing.create("Place");
  expect(new Headers(fetcher.mock.lastCall?.[1]?.headers).get("X-Organization")).toBe("3");
  setPlaceKey("guest");
  expect(sceneHeaders()).toEqual({ Authorization: "Bearer guest" });
});

it("keeps the selected team on recording control requests through completion", async () => {
  const { changed } = await open();
  await create();
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  const { uploadRecording } = await import("../capture/upload");
  const seen: (string | null)[] = [];
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
    seen.push(new Headers(init.headers).get("X-Organization"));
    return Response.json(
      url.endsWith("/recordings")
        ? { captureId: "capture", token: "handoff" }
        : { file: { id: "file" }, upload: { parts: [], nextPartNumber: null } },
    );
  });
  await uploadRecording({
    access: { placeId: "place", key: null },
    sensorId: "sensor",
    recording: new Blob(["video"], { type: "video/webm" }),
    startedAt: 0,
    duration: 1,
    seeds: [],
    width: 320,
    height: 240,
    onProgress: () => undefined,
  });
  expect(seen).toEqual(["3", "3", "3"]);
});

it("offers an ownership choice on a shared deletion refusal", async () => {
  await open();
  vi.stubGlobal("fetch", () => Response.json({ code: "shared_organization" }, { status: 409 }));
  click("Delete account");
  fireEvent.click(
    within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete account" }),
  );
  expect(await screen.findByText("Choose a new Owner or delete the team")).toBeVisible();
});
