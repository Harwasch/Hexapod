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

for (const figure of document.querySelectorAll<HTMLElement>("[data-scene]")) {
  initScene(figure);
}
initDock();

/**
 * The hero scene: every part is a CSS animation on one shared clock (scenes.ts). Pause, play and
 * replay act on all of them; dragging across the scene scrubs the clock, so the visitor can compare
 * the hillside before and after the pass. Reduced motion starts at the finished frame.
 */
function initScene(figure: HTMLElement): void {
  const stage = figure.querySelector<HTMLElement>(".scene-stage");
  const toggle = figure.querySelector<HTMLButtonElement>(".scene-toggle");
  const count = figure.querySelector<HTMLOutputElement>("output[data-total]");
  // Older engines (and jsdom) lack the Web Animations API: the CSS still plays, without controls.
  if (!stage || !toggle || typeof figure.getAnimations !== "function") return;
  const total = Number(figure.dataset.seconds ?? "5") * 1000;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  figure.dataset.ready = "";
  // CSS animations only (not hover transitions), collected once: the set never changes.
  let cached: Animation[] | null = null;
  const animations = () =>
    (cached ??= figure
      .getAnimations({ subtree: true })
      .filter((animation) => animation instanceof CSSAnimation));
  const plants = [...figure.querySelectorAll<SVGGElement>(".plant")].map(
    (plant) => parseFloat(plant.style.getPropertyValue("--d")) * 1000,
  );
  const setState = (state: "playing" | "paused" | "ended" | "scrub") => {
    figure.dataset.state = state;
    toggle.dataset.state = state === "scrub" ? "ended" : state;
    toggle.setAttribute(
      "aria-label",
      state === "playing"
        ? "Pause animation"
        : state === "paused"
          ? "Play animation"
          : "Replay animation",
    );
  };
  const showCount = (ms: number) => {
    if (count) count.value = String(plants.filter((delay) => delay + 240 <= ms).length);
  };
  const seek = (ms: number) => {
    for (const animation of animations()) {
      animation.pause();
      animation.currentTime = ms;
    }
    showCount(ms);
    stage.setAttribute("aria-valuenow", String(Math.round((ms / total) * 100)));
  };
  let frame = 0;
  const tick = () => {
    const clock = animations()[0]?.currentTime;
    showCount(typeof clock === "number" ? clock : total);
    if (figure.dataset.state === "playing") frame = requestAnimationFrame(tick);
  };
  const play = (from?: number) => {
    for (const animation of animations()) {
      if (from !== undefined) animation.currentTime = from;
      animation.play();
    }
    setState("playing");
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(tick);
    void Promise.all(animations().map((animation) => animation.finished)).then(
      () => {
        if (figure.dataset.state === "playing") {
          setState("ended");
          showCount(total);
          stage.setAttribute("aria-valuenow", "100");
        }
      },
      () => undefined,
    );
  };
  if (reduced) {
    seek(total);
    setState("ended");
  } else {
    play();
  }
  toggle.addEventListener("click", () => {
    const state = figure.dataset.state;
    if (state === "playing") {
      for (const animation of animations()) animation.pause();
      setState("paused");
    } else if (state === "paused") {
      play();
    } else if (reduced) {
      seek(total);
    } else {
      play(0);
    }
  });
  // Scrub: a horizontal drag maps the finger's x across the scene onto the clock.
  const scrubTo = (clientX: number) => {
    const box = stage.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (clientX - box.left) / box.width));
    seek(ratio * total);
  };
  stage.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    stage.setPointerCapture(event.pointerId);
    setState("scrub");
    scrubTo(event.clientX);
  });
  stage.addEventListener("pointermove", (event) => {
    if (stage.hasPointerCapture(event.pointerId)) scrubTo(event.clientX);
  });
  const release = (event: PointerEvent) => {
    if (stage.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
  };
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);
  // Keyboard: arrows step the clock once the scene has focus.
  stage.tabIndex = 0;
  stage.setAttribute("role", "slider");
  stage.setAttribute("aria-label", "Before and after: drag or use arrow keys");
  stage.setAttribute("aria-valuemin", "0");
  stage.setAttribute("aria-valuemax", "100");
  stage.setAttribute("aria-valuenow", reduced ? "100" : "0");
  stage.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const clock = Number(animations()[0]?.currentTime ?? total);
    const next = Math.min(
      total,
      Math.max(0, clock + (event.key === "ArrowRight" ? 1 : -1) * total * 0.1),
    );
    setState("scrub");
    seek(next);
  });
}

/** The phone dock steps aside once the form is on screen or a field has focus. */
function initDock(): void {
  const dock = document.querySelector<HTMLElement>("[data-dock]");
  const reserve = document.querySelector<HTMLElement>("#reserve");
  if (!dock || !reserve || typeof IntersectionObserver === "undefined") return;
  let formVisible = false;
  let typing = false;
  const update = () => {
    if (formVisible || typing) dock.dataset.hidden = "";
    else delete dock.dataset.hidden;
  };
  new IntersectionObserver(
    ([entry]) => {
      formVisible = Boolean(entry?.isIntersecting);
      update();
    },
    { rootMargin: "0px 0px -15% 0px" },
  ).observe(reserve);
  document.addEventListener("focusin", (event) => {
    typing = event.target instanceof HTMLElement && event.target.matches("input, select, textarea");
    update();
  });
  document.addEventListener("focusout", () => {
    typing = false;
    update();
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
// The lab's old address for this page (lab/hillside) is a preview: its visits are not counted.
if (!document.body.dataset.alias) void trackView();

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
    if (sending || received || !validate(form)) return;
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
        status.dataset.tone = "ok";
        status.textContent = "Reserved for 2027. We’ll email you about fit and timing.";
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

/** Inline errors next to each field; focus goes to the first one. Returns true when valid. */
function validate(form: HTMLFormElement): boolean {
  const messages: Record<string, string> = {
    valueMissing: "Required",
    typeMismatch: "Check this email",
    patternMismatch: "A number, like 12 or 2.5",
  };
  let first: HTMLElement | null = null;
  for (const control of form.querySelectorAll<
    HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
  >(".field input, .field select, .field textarea")) {
    const label = control.closest(".field");
    label?.querySelector(".field-error")?.remove();
    control.removeAttribute("aria-invalid");
    control.removeAttribute("aria-describedby");
    if (control.validity.valid) continue;
    const key = Object.keys(messages).find((name) => control.validity[name as keyof ValidityState]);
    const error = document.createElement("span");
    error.className = "field-error";
    error.id = `${control.id}-error`;
    error.textContent = (key && messages[key]) ?? "Check this field";
    label?.append(error);
    control.setAttribute("aria-invalid", "true");
    control.setAttribute("aria-describedby", error.id);
    first ??= control;
  }
  first?.focus();
  return first === null;
}
