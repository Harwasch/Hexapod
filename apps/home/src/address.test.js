import { expect, it } from "vitest";
import { addresses, written } from "./address.js";

const at = (p) => ({ country_code: "us", state_code: "IL", city: "Chicago", ...p });

it("writes what it finds as people do, and each address once", () => {
  const tower = { result_type: "building", housenumber: "233", street: "South Wacker Drive" };
  const results = [
    at({ ...tower, postcode: "60606", name: "Willis Tower" }),
    at({ ...tower, postcode: "60606", name: "Skydeck" }),
    at({ result_type: "street", street: "Wacker Drive" }),
    at({ ...tower, country_code: "ca", state_code: "ON" }),
    at({ result_type: "city", street: undefined }),
  ];
  expect(written({ results }, "233 wacker")).toEqual([
    "233 South Wacker Drive, Chicago, IL 60606",
    "233 Wacker Drive, Chicago, IL",
  ]);
  expect(written({ results }, "wacker")[1]).toBe("Wacker Drive, Chicago, IL");
  expect(written({}, "x")).toEqual([]);
});

it("leaves the field a plain one without a key", () => {
  // Nothing of it may be touched, so anything at all would throw.
  const field = new Proxy({}, { get: (_, name) => expect.fail(`used ${String(name)}`) });
  addresses(field, field, { key: "" });
});
