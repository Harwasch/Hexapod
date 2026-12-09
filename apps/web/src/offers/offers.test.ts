import { describe, expect, it } from "vitest";
import { brand } from "../brand";
import { offerPrices, refCode } from "./config";
import { offerDocument, renderPage } from "./page";
import { offerEntry } from "./routes";

describe("offer attribution", () => {
  it("accepts opaque ref codes and drops identifying or malformed values", () => {
    expect(refCode("?ref=eci-josh")).toBe("eci-josh");
    expect(refCode("?ref=HOA_2027")).toBe("HOA_2027");
    for (const search of [
      "",
      "?ref=",
      "?ref=a%40example.com",
      "?ref=%3Cscript%3E",
      `?ref=${"a".repeat(81)}`,
    ]) {
      expect(refCode(search)).toBeNull();
    }
  });
});

describe("offer documents", () => {
  it("rewrites only exact offer URLs and keeps attribution query strings", () => {
    expect(offerEntry("/offers?ref=eci-josh")).toBe("/offers/index.html?ref=eci-josh");
    expect(offerEntry("/offers/restoration/")).toBe("/offers/restoration/index.html");
    expect(offerEntry("/offers/zone-0")).toBe("/offers/zone-0/index.html");
    expect(offerEntry("/offers/unknown")).toBeNull();
    expect(offerEntry("/offers/restoration/index.html")).toBeNull();
    expect(offerEntry("/index.html")).toBeNull();
  });
  it("renders complete readable content before JavaScript, with configured brand and prices", () => {
    const html = offerDocument(
      '<html><head><title>Field services</title><!-- brand-style --></head><body data-offer-page="restoration"><!-- offer-content --></body></html>',
    );
    expect(html).toContain(brand.name);
    expect(html).toContain(`$${offerPrices.restoration.light}`);
    expect(html).toContain("teleoperated");
    expect(html).toContain("Simulated illustration");
    expect(html).not.toContain("<!-- offer-content -->");
  });
  it("keeps the uninitialised form inert and gives native submits no named personal data", () => {
    document.body.innerHTML = renderPage("zone-0");
    expect(document.querySelector('button[type="submit"]')).toBeDisabled();
    expect(document.querySelectorAll("form [name]")).toHaveLength(0);
    expect(document.querySelectorAll("form input[type=number]")).toHaveLength(0);
    expect(document.querySelector("#homeCity")).toBeRequired();
  });
  it("leaves unrelated HTML entries alone", () => {
    expect(offerDocument("<h1>Globe</h1>")).toBe("<h1>Globe</h1>");
  });
});
