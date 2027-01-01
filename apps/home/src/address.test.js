import { expect, it } from "vitest";
import { written } from "./address.js";

const at = (p) => ({ properties: { countrycode: "US", state: "Illinois", city: "Chicago", ...p } });

it("writes what it finds as people do, and each address once", () => {
  const tower = { type: "house", housenumber: "233", street: "South Wacker Drive" };
  const features = [
    at({ ...tower, postcode: "60606", name: "Willis Tower" }),
    at({ ...tower, postcode: "60606", name: "Skydeck" }),
    at({ type: "street", name: "Wacker Drive" }),
    at({ ...tower, countrycode: "CA", state: "Ontario" }),
    at({ type: "house", housenumber: "1", city: undefined, street: "A Street" }),
  ];
  expect(written({ features }, "233 wacker")).toEqual([
    "233 South Wacker Drive, Chicago, IL 60606",
    "233 Wacker Drive, Chicago, IL",
  ]);
  expect(written({ features }, "wacker")[1]).toBe("Wacker Drive, Chicago, IL");
  expect(written({}, "x")).toEqual([]);
});
