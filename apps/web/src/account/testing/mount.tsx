import { createRoot } from "react-dom/client";
import { restore } from "../../scene/account";
import "../../scene/scene.css";
import "../../scene/index.css";
import { runtime } from "../runtime";
import { AccountEntry } from "../index";
import { fixture } from "./fake";

const host = document.getElementById("test");
if (import.meta.env.DEV && host) {
  const mode = new URLSearchParams(location.search).get("mode") ?? "owner";
  const fake = fixture(mode);
  Object.assign(runtime, { env: fake.env, services: fake.services });
  window.fetch = fake.fetch;
  window.addEventListener("fixture-state", (e) => {
    if (e instanceof CustomEvent && typeof e.detail === "string") fake.controls.state = e.detail;
  });
  if (location.hash) window.dispatchEvent(new Event("hashchange"));
  if (mode !== "challenge" && mode !== "guest") await restore();
  const root = createRoot(host);
  const reset = () => location.reload();
  root.render(<AccountEntry changed={reset} signIn={reset} />);
}
