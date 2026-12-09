import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderPage } from "./page";
import type { OfferSlug } from "./config";

const requests: { url: string; body: Record<string, unknown> }[] = [];

beforeEach(() => {
  vi.resetModules();
  requests.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, options: RequestInit) => {
      if (typeof options.body !== "string") throw new Error("Expected a JSON request body");
      requests.push({ url, body: JSON.parse(options.body) as Record<string, unknown> });
      return Promise.resolve(new Response(JSON.stringify({ status: "received" }), { status: 202 }));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  delete document.body.dataset.offerPage;
});

async function mount(slug: OfferSlug) {
  history.replaceState({}, "", `/offers/${slug}?ref=eci-josh`);
  document.body.dataset.offerPage = slug;
  document.body.innerHTML = renderPage(slug);
  await import("./main");
  const values = {
    name: "Alex Field",
    email: "alex@example.com",
    role: slug === "restoration" ? "Restoration contractor" : "Homeowner",
    siteLocation: "Marin County",
    approxAcres: "10",
    homeCity: "Mill Valley",
    timing: "Spring 2027",
  };
  for (const [id, value] of Object.entries(values)) {
    const field = document.getElementById(id) as HTMLInputElement | HTMLSelectElement | null;
    if (field) field.value = value;
  }
  const form = document.querySelector<HTMLFormElement>("form");
  if (!form) throw new Error("Missing reservation form");
  return form;
}

describe("reservation browser flow", () => {
  it.each(["restoration", "zone-0"] as const)(
    "attributes a %s send to the viewed campaign and does not send twice",
    async (slug) => {
      const form = await mount(slug);
      form.dispatchEvent(new Event("submit", { cancelable: true }));
      await vi.waitFor(() =>
        expect(document.getElementById("form-status")).toHaveTextContent(
          "Your interest is reserved",
        ),
      );
      expect(requests).toHaveLength(2);
      expect(requests[0]?.body.id).toBeTypeOf("string");
      expect(requests[0]?.body).toEqual({
        id: requests[0]?.body.id,
        offerSlug: slug,
        ref: "eci-josh",
        priceVersion: "2027-test-01",
      });
      expect(requests[1]?.body).toMatchObject({
        viewId: requests[0]?.body.id,
        offerSlug: slug,
        ref: "eci-josh",
        email: "alex@example.com",
        approxAcres: slug === "restoration" ? 10 : null,
        homeCity: slug === "zone-0" ? "Mill Valley" : null,
      });
      form.dispatchEvent(new Event("submit", { cancelable: true }));
      expect(requests).toHaveLength(2);
      expect(document.querySelector("a[data-offer-link]")).toHaveAttribute(
        "href",
        expect.stringContaining("ref=eci-josh"),
      );
    },
  );

  it("retains fields and an idempotent request id when a response is lost", async () => {
    const form = await mount("restoration");
    const ids: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, options: RequestInit) => {
        if (typeof options.body !== "string") throw new Error("Expected a JSON request body");
        const body = JSON.parse(options.body) as Record<string, unknown>;
        ids.push(body.id);
        return ids.length === 1
          ? Promise.reject(new Error("offline"))
          : Promise.resolve(new Response('{"status":"received"}', { status: 202 }));
      }),
    );
    form.dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() =>
      expect(document.getElementById("form-status")).toHaveTextContent("Check your connection"),
    );
    expect(document.getElementById("email")).toHaveValue("alex@example.com");
    expect(document.querySelector('button[type="submit"]')).toBeEnabled();
    form.dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() =>
      expect(document.getElementById("form-status")).toHaveTextContent("Your interest is reserved"),
    );
    expect(ids).toHaveLength(2);
    expect(ids[0]).toBe(ids[1]);
  });

  it("does not claim success for an unrelated 200 response", async () => {
    const form = await mount("zone-0");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>fallback</html>")));
    form.dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() =>
      expect(document.getElementById("form-status")).toHaveTextContent("couldn’t confirm"),
    );
    expect(document.querySelector('button[type="submit"]')).toBeEnabled();
  });
});
