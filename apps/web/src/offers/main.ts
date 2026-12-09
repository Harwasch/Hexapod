import "./offers.css";
import { offerPrices, refCode, type OfferPage } from "./config";
import type { components } from "@twin/contracts";

const page = document.body.dataset.offerPage as OfferPage;
const ref = refCode(location.search);
const base = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
const viewId = crypto.randomUUID();

for (const link of document.querySelectorAll<HTMLAnchorElement>("a[data-offer-link]")) {
  if (ref) {
    const target = new URL(link.href);
    target.searchParams.set("ref", ref);
    link.href = target.href;
  }
}

for (const button of document.querySelectorAll<HTMLButtonElement>(".motion-toggle")) {
  button.addEventListener("click", () => {
    // The label names the action (Pause/Play); no aria-pressed, which would contradict a changing label.
    const figure = button.closest<HTMLElement>(".scene");
    const paused = figure?.dataset.paused !== "true";
    button.textContent = paused ? "Play animation" : "Pause animation";
    if (figure) figure.dataset.paused = String(paused);
  });
}

/** Anonymous events contain only campaign attribution, never form fields or the full URL. */
async function trackView(): Promise<void> {
  const payload: components["schemas"]["OfferViewCreate"] = {
    id: viewId,
    offerSlug: page,
    ref,
    priceVersion: offerPrices.version,
  };
  // Retry transient failures once with the same id: a lost response cannot double-count a view.
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const response = await fetch(`${base}/api/v1/offers/views`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "omit",
        keepalive: true,
        signal: AbortSignal.timeout(8000),
      });
      if (response.ok || response.status < 500) return;
    } catch {
      // An unavailable tracker must not stop a visitor reading or reserving.
    }
    if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 1500));
  }
}
void trackView();

const form = document.querySelector<HTMLFormElement>("#reservation-form");
if (form && page !== "offers") {
  const button = form.querySelector<HTMLButtonElement>('button[type="submit"]');
  const status = document.querySelector<HTMLElement>("#form-status");
  if (!button || !status) throw new Error("Offer form is missing its submit controls");
  const value = (key: string) =>
    form
      .querySelector<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
        `[data-field="${key}"]`,
      )
      ?.value.trim() ?? "";
  let sending = false;
  let received = false;
  let requestId = crypto.randomUUID();
  const label = button.innerHTML;
  button.disabled = false;
  form.addEventListener("input", () => {
    if (sending || received) return;
    requestId = crypto.randomUUID();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (sending || received || !form.reportValidity()) return;
    const payload: components["schemas"]["OfferReservationCreate"] = {
      id: requestId,
      viewId,
      offerSlug: page,
      ref,
      priceVersion: offerPrices.version,
      name: value("name"),
      email: value("email"),
      organisation: value("organisation"),
      role: value("role"),
      siteLocation: value("siteLocation"),
      approxAcres: page === "restoration" ? Number(value("approxAcres")) : null,
      homeCity: page === "zone-0" ? value("homeCity") : null,
      timing: value("timing"),
      notes: value("notes"),
      website: value("website"),
    };
    sending = true;
    button.disabled = true;
    button.textContent = "Sending…";
    status.textContent = "";
    // Keep the submitted fields stable until the response arrives.
    const fields = [
      ...form.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
        "input, select, textarea",
      ),
    ];
    for (const field of fields) field.disabled = true;
    void (async () => {
      try {
        const response = await fetch(`${base}/api/v1/offers/reservations`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          credentials: "omit",
          signal: AbortSignal.timeout(15_000),
        });
        if (!response.ok) {
          status.textContent =
            response.status === 429
              ? "Too many attempts. Please wait a minute and try again. Your details are still here."
              : response.status === 422
                ? "Please check your email, location and other details, then try again. Nothing was reserved."
                : "We couldn’t confirm your reservation. Please try again. Your details are still here.";
          return;
        }
        const body: unknown = await response.json();
        if (
          !body ||
          typeof body !== "object" ||
          !("status" in body) ||
          body.status !== "received"
        ) {
          throw new Error("Unconfirmed response");
        }
        received = true;
        status.textContent =
          "Thank you. Your interest is reserved for 2027. We’ll email you to discuss fit and timing. No payment has been taken; a service slot is not yet confirmed.";
        button.textContent = "Reservation received";
      } catch {
        status.textContent =
          "We couldn’t confirm your reservation. Check your connection and try again. Your details are still here.";
      } finally {
        sending = false;
        if (!received) {
          button.disabled = false;
          button.innerHTML = label;
          for (const field of fields) field.disabled = false;
        }
        status.focus();
      }
    })();
  });
}
