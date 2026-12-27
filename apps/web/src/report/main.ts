/** The /report page (report.html): anyone can report a problem with a place. */
import { check, placeFrom, send, type Report } from "./form";

function find(selector: string): Element {
  const found = document.querySelector(selector);
  if (!found) throw new Error(`report.html has no ${selector}`);
  return found;
}

const form = find("#report") as HTMLFormElement;
const error = find("#error") as HTMLElement;
const sent = find("#sent") as HTMLElement;
const button = find("#report button") as HTMLButtonElement;

const field = (name: keyof Report) =>
  form.elements.namedItem(name) as HTMLInputElement | HTMLTextAreaElement;

async function submit(): Promise<void> {
  const report: Report = {
    place: field("place").value,
    reason: field("reason").value,
    email: field("email").value,
    website: field("website").value,
  };
  const wrong = check(report);
  for (const name of ["reason", "email"] as const)
    field(name).setAttribute("aria-invalid", String(wrong?.field === name));
  error.textContent = wrong?.message ?? "";
  if (wrong) {
    field(wrong.field).focus();
    return;
  }
  button.disabled = true;
  const failed = await send(report, { base: import.meta.env.VITE_API_BASE_URL ?? "" });
  button.disabled = false;
  if (failed) {
    error.textContent = failed;
    return;
  }
  form.hidden = true;
  sent.textContent = "Report sent";
  sent.focus();
}

field("place").value = placeFrom(location.search);
form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!button.disabled) void submit();
});
button.disabled = false;
