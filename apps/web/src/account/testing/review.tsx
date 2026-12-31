// Entry for the standalone design review. Drive the same controls as a visitor.
import { createRoot } from "react-dom/client";
import { AccountEntry } from "../index";
import type { Role } from "../access";
import { runtime } from "../runtime";
import { fixture } from "./fake";
import { customerToken, identify } from "./identity";

interface Scenario {
  screen: string;
  heading: string;
  state: string;
  role: Role;
}
const { screen, heading, state, role } = JSON.parse(
  decodeURIComponent(document.body.dataset.preview ?? ""),
) as Scenario;
const gate = ["terms", "deletion", "challenge"].includes(screen);
const landing = ["invite", "link"].includes(screen);
const mode = gate
  ? screen
  : landing
    ? "owner"
    : ["enroll", "codes", "saved"].includes(state)
      ? "empty"
      : state;
// Keep the example seven-day deadlines valid whenever this standalone file is opened.
Date.now = () => Date.UTC(2026, 11, 30, 14, 35);
const fake = fixture(mode, role);
Object.assign(runtime, { env: fake.env, services: fake.services });
window.fetch = fake.fetch;
let online = true;
Object.defineProperty(navigator, "onLine", { get: () => online });
Object.defineProperty(navigator, "clipboard", { value: { writeText: () => Promise.resolve() } });
if (landing) {
  const fragment = screen === "invite" ? "invite=" : "link/";
  history.replaceState(
    null,
    "",
    location.href + "#" + fragment + (state === "empty" ? "bad" : "x".repeat(43)),
  );
  window.dispatchEvent(new Event("hashchange"));
}
identify(screen !== "challenge" && state !== "guest");
const host = document.getElementById("test");
if (!host) throw Error("Missing preview");
const root = createRoot(host);
let revision = 0;
let challenge = screen === "challenge";
function show() {
  root.render(
    <AccountEntry
      key={++revision}
      signIn={() => {
        fake.controls.fresh = true;
        identify(true);
        show();
      }}
      changed={() => {
        if (challenge) {
          challenge = false;
          identify(true);
        }
        show();
      }}
    />,
  );
}

function notice(label: string) {
  const modal = document.createElement("dialog");
  modal.className = "tv-account tv-confirm";
  const title = document.createElement("h2");
  title.textContent = label;
  const close = document.createElement("button");
  close.textContent = "Close";
  close.onclick = () => modal.close();
  modal.onclose = () => modal.remove();
  modal.append(title, close);
  document.body.append(modal);
  modal.showModal();
}
fake.controls.notify = notice;
document.addEventListener(
  "click",
  (event) => {
    const node = event.target;
    if (!(node instanceof Element)) return;
    const link = node.closest("a");
    if (link) {
      event.preventDefault();
      notice(link.textContent);
    }
    if (node.closest("button")?.textContent === "Refresh") fake.refreshExport();
  },
  true,
);

async function until<T>(read: () => T | undefined | null): Promise<T> {
  for (let frame = 0; frame < 240; frame++) {
    const found = read();
    if (found) return found;
    await new Promise(requestAnimationFrame);
  }
  throw Error("Review state unavailable");
}
async function click(name: string) {
  const target = await until(() =>
    Array.from(document.querySelectorAll<HTMLElement>("button,summary")).find(
      (el) =>
        (el.getAttribute("aria-label") ?? el.textContent.trim()) === name &&
        el.getClientRects().length,
    ),
  );
  target.click();
}
function change(selector: string, value: string) {
  const field = document.querySelector<HTMLInputElement | HTMLSelectElement>(selector);
  if (!field) throw Error("Missing field");
  field.value = value;
  field.dispatchEvent(new Event("change", { bubbles: true }));
}
async function preset() {
  show();
  const fail = state === "loading" || state === "error";
  if (!gate && !landing) {
    if (screen === "account" && fail) fake.controls.state = state;
    await click("Account");
    if (screen !== "account") {
      await until(() => document.querySelector("nav"));
      if (fail) fake.controls.state = state;
      await click(
        screen === "organization"
          ? "Lake Studio " +
              (mode === "suspended" ? "Suspended" : role.charAt(0).toUpperCase() + role.slice(1))
          : heading,
      );
    }
  }
  await until(() => document.querySelector("h1")?.textContent === heading);
  if (fail && (gate || landing)) {
    fake.controls.state = state;
    if (screen === "challenge") change('[name="code"]', "123456");
    if (screen === "terms")
      document
        .querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
        .forEach((el) => el.click());
    const actions: Record<string, string> = {
      invite: "Accept",
      link: "Open place",
      terms: "Accept",
      deletion: "Keep account",
      challenge: "Verify",
    };
    await click(actions[screen] ?? "");
  }
  if (fail) {
    await until(() =>
      document.body.textContent.includes(
        state === "loading"
          ? gate || landing
            ? "Saving"
            : "Loading"
          : gate || landing
            ? "Couldn’t complete"
            : "Unavailable",
      ),
    );
    fake.controls.state = "ready";
  } else {
    await until(() => !document.querySelector(".tv-state[role=status]"));
  }
  if (state === "offline") {
    online = false;
    window.dispatchEvent(new Event("offline"));
  }
  if (state === "backup") await click("Backup code");
  if (state === "preview") await click("Open place");
  if (state === "filters") await click("Filters");
  if (state.startsWith("limit-")) change('select[name="expires"]', state.slice(6));
  if (state === "detail")
    await until(() => document.querySelector<HTMLElement>("details:nth-of-type(2) summary")).then(
      (el) => el.click(),
    );
  if (state === "email" || state === "password") await click("Change " + state);
  if (["enroll", "codes", "saved"].includes(state)) {
    await click("Set up");
    await until(() => document.querySelector(".tv-setup"));
    if (state !== "enroll") {
      change('[name="code"]', "123456");
      await click("Verify");
      const checkbox = await until(() =>
        document.querySelector<HTMLInputElement>(".tv-saved input"),
      );
      if (state === "saved") checkbox.click();
    }
  }
  if (state === "revoke")
    await click(screen === "security" ? "Revoke Tablet" : "Revoke river@example.com");
  if (state === "remove") await click("Remove Jules Park");
  if (state === "links") await click("Allow links");
  if (state === "transfer" || state === "stale") {
    change('[name="owner"]', "jules");
    await click("Transfer");
    if (state === "stale") {
      const button = await until(() =>
        document.querySelector<HTMLButtonElement>(".tv-confirm button:last-child"),
      );
      button.click();
      await until(() => document.querySelector(".tv-notice button"));
    }
  }
  if (state === "shorten") change(".tv-duration select", "30");
  if (state === "delete") await click(screen === "team" ? "Delete organization" : "Delete account");
  if (state === "restore") await click("Cancel deletion");
  if (state === "support") await click("Grant");
  if (state === "retention") change(".tv-panel > label select", "30");
  if (state === "issued") await click("Create link");
  if (state === "offline") await until(() => document.body.textContent.includes("Offline"));
  if (state === "issued") await until(() => document.body.textContent.includes("Copy link"));
  if (state === "preview") await until(() => document.body.textContent.includes("West garden"));
  await new Promise(requestAnimationFrame);
  await document.fonts.ready;
  document.querySelector(".tv-page")?.scrollTo(0, 0);
  document.documentElement.dataset.ready = screen + "-" + state + "-" + role;
}
void preset().catch(() => {
  document.documentElement.dataset.ready = "error";
  if (!customerToken()) identify(true);
  notice("Review unavailable");
});
