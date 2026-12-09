/** Experimental prices, not quotes. Bump the version whenever a prospect sees a new price. */
export const offerPrices = {
  version: "2027-test-01",
  restoration: { light: 450, medium: 900, pilotAcres: 10, pilot: 12_000 },
  zone0: { annual: 900 },
} as const;

export type OfferSlug = "restoration" | "zone-0";
export type OfferPage = OfferSlug | "offers";
export const money = (amount: number) => `$${amount.toLocaleString("en-US")}`;

/** Ref codes are opaque campaign labels, never names/emails or entire referring URLs. */
export function refCode(search: string): string | null {
  const value = new URLSearchParams(search).get("ref");
  return value && /^[A-Za-z0-9_-]{1,80}$/.test(value) ? value : null;
}
