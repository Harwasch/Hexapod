import { expect, it } from "vitest";
import { paymentAmount } from "./staffApi";

it("converts only exact amounts in the selected payment's currency", () => {
  const payment = { reference: "p", name: "A", currency: "USD", decimals: 2, available: 1250 };
  expect(paymentAmount("12.50", payment)).toBe(1250);
  expect(paymentAmount("1.15", payment)).toBe(115);
  expect(paymentAmount("1.1", payment)).toBe(110);
  expect(paymentAmount("99", { ...payment, decimals: 0 })).toBe(99);
  expect(paymentAmount("0.005", { ...payment, decimals: 3 })).toBe(5);
  for (const input of ["+1", "-1", "0.00", "12.501", "1e1", "1.230", "12.51", "NaN"])
    expect(() => paymentAmount(input, payment)).toThrow();
  expect(() => paymentAmount("1", { ...payment, decimals: 1 })).toThrow();
  expect(() => paymentAmount("1000000", { ...payment, available: 100000000 })).toThrow();
  expect(() => paymentAmount("1.0", { ...payment, decimals: 0 })).toThrow();
});
