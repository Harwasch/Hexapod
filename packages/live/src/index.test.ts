import { expect, test } from "vitest";
import vectors from "../fixtures/v1.json";
import { decode, encode, Dial, offset, presets, type Level } from "./index";
test("v1 packets and dial", () => {
  expect(presets).toEqual(vectors.presets);
  for (const { body } of vectors.controls) {
    expect(JSON.stringify(JSON.parse(body))).toBe(body);
  }
  const dial = new Dial("Idle");
  for (const [ms, difference, pin, level] of vectors.steps) {
    dial.pin = (pin === "" ? null : pin) as Level | null;
    expect(dial.step(Number(ms), Number(difference))).toBe(level);
  }
  for (const [ms, duration, pin, level] of vectors.boostSteps) {
    dial.pin = (pin === "" ? null : pin) as Level | null;
    dial.boost(Number(ms), Number(duration));
    expect(dial.step(Number(ms), 0)).toBe(level);
  }
  for (const [kind, hex] of Object.entries(vectors.packets)) {
    const bytes = Uint8Array.from(hex.match(/../g) ?? [], (s) => parseInt(s, 16));
    const p = decode(bytes);
    expect(p.kind).toBe(kind);
    expect(p.ms).toBe(1797732123456);
    expect(encode(p)).toEqual(bytes);
    expect(() => decode(bytes.slice(0, -1))).toThrow();
  }
  expect(offset(10, 20, 14)).toBe(8);
});
