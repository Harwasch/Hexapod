import { expect, it } from "vitest";

import { readAccess } from "./access";

function storage() {
  const kept = new Map<string, string>();
  return {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
  };
}

it("keeps a scanned key for its own place, across a reload without it", () => {
  const s = storage();
  expect(readAccess("#place/wo_pk_abc", s)).toEqual({ placeId: "place", key: "wo_pk_abc" });
  expect(readAccess("#place", s)).toEqual({ placeId: "place", key: "wo_pk_abc" });
  expect(readAccess("#other", s)).toEqual({ placeId: "other", key: null });
});
