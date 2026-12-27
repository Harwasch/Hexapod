import { describe, expect, it } from "vitest";
import { COLUMNS, ROWS, encoderColor, lumaPrint, printBase64 } from "./print";
import { bars, missing } from "./quality";

function image(width: number, height: number, pixel: (x: number, y: number) => number[]) {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) data.set([...pixel(x, y), 255], (y * width + x) * 4);
  return data;
}

describe("lumaPrint", () => {
  it("uses the luma Chromium makes: full-range BT.709", () => {
    const luma = (r: number, g: number, b: number) =>
      lumaPrint(
        image(64, 36, () => [r, g, b]),
        64,
        36,
        "bt709-full",
      )[0];
    expect([luma(0, 0, 0), luma(255, 255, 255)]).toEqual([0, 255]);
    expect([luma(255, 0, 0), luma(0, 255, 0), luma(0, 0, 255)]).toEqual([54, 182, 18]);
  });
  it("picks the encoding by engine: Chrome on iOS is WebKit", () => {
    expect(encoderColor("Mozilla/5.0 (Linux; Android 16) Chrome/149.0 Mobile Safari/537.36")).toBe(
      "bt709-full",
    );
    expect(encoderColor("Mozilla/5.0 (iPhone) CriOS/149.0 Mobile Safari/604.1")).toBe(
      "bt601-video",
    );
    expect(encoderColor("Mozilla/5.0 (iPhone) Version/27.0 Safari/604.1")).toBe("bt601-video");
  });
  it("uses video-range BT.601 luma elsewhere", () => {
    const black = lumaPrint(
      image(64, 36, () => [0, 0, 0]),
      64,
      36,
      "bt601-video",
    );
    const white = lumaPrint(
      image(64, 36, () => [255, 255, 255]),
      64,
      36,
      "bt601-video",
    );
    expect(black.length).toBe(COLUMNS * ROWS);
    expect(new Set(black)).toEqual(new Set([16]));
    expect(new Set(white)).toEqual(new Set([235]));
  });
  it("averages each cell of a 32 x 18 grid, row major", () => {
    // Left half black, right half white: columns 0-15 dark, 16-31 bright, in every row.
    const p = lumaPrint(
      image(320, 180, (x) => (x < 160 ? [0, 0, 0] : [255, 255, 255])),
      320,
      180,
      "bt601-video",
    );
    for (let row = 0; row < ROWS; row++) {
      expect(p[row * COLUMNS + 15]).toBe(16);
      expect(p[row * COLUMNS + 16]).toBe(235);
    }
  });
  it("encodes 576 bytes as the 768 characters the worker expects", () => {
    expect(printBase64(new Uint8Array(COLUMNS * ROWS)).length).toBe((COLUMNS * ROWS * 4) / 3);
  });
  it("refuses an image smaller than the grid", () => {
    expect(() => lumaPrint(new Uint8ClampedArray(16 * 9 * 4), 16, 9, "bt709-full")).toThrow();
  });
});

describe("quality bars", () => {
  const none = { position: false, depth: false, motion: false, pixels: 1920, fps: 30 };
  it("ranks what the device offers", () => {
    expect(bars({ ...none, position: true, depth: true, motion: true })).toBe(4);
    expect(bars({ ...none, position: true, motion: true })).toBe(3);
    expect(bars({ ...none, motion: true })).toBe(2);
    expect(bars({ ...none, motion: true, pixels: 640 })).toBe(1);
    expect(bars(none)).toBe(1);
  });
  it("lists what is missing, most important first", () => {
    expect(missing({ ...none, motion: true, fps: 12 })).toEqual(["position", "depth", "fps"]);
  });
});
