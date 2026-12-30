import { expect, test } from "vitest";
import { clock, day, date } from "./times";
test("scan dates use the local day and only name a different year", () => {
  const now = new Date(2027, 0, 2, 0, 4).getTime();
  expect(day(now, now)).toBe("Today");
  expect(day(new Date(2027, 0, 1).getTime(), now)).toBe("Jan 1");
  expect(date(new Date(2026, 11, 31).getTime(), now)).toBe("Dec 31, 2026");
  expect(clock(now)).toBe("00:04");
  expect(clock(new Date(2026, 11, 31, 15, 23, 7).getTime(), true)).toBe("15:23:07");
});
