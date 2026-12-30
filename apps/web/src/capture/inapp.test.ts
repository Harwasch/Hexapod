import { describe, expect, it } from "vitest";
import { readAccess } from "./access";
import { cameraless, linkOf } from "./inapp";

const camera = { getUserMedia: () => Promise.reject(new Error("unused")) };
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15";
const PIXEL = "Mozilla/5.0 (Linux; Android 16; Pixel 9";

describe("a browser with no camera to give", () => {
  it.each([
    ["Safari", IPHONE, camera, false],
    ["Chrome on Android", PIXEL + ") Chrome/140", camera, false],
    ["standalone Chrome without camera support", PIXEL + ") Chrome/140", undefined, false],
    ["an iPhone app's page", IPHONE, undefined, true],
    ["an Android app's page", PIXEL + "; wv) Chrome/140", camera, true],
  ])("%s", (_name, userAgent, mediaDevices, without) => {
    expect(cameraless({ userAgent, mediaDevices })).toBe(without);
  });
});

describe("the link to open elsewhere", () => {
  it("starts afresh for a visitor with no place yet", () => {
    expect(linkOf({ placeId: "", key: null }, "https://a.example")).toBe("https://a.example/scan");
  });
  it("opens the same place with the same key", () => {
    const access = { placeId: "place-1", key: "wo_pk_abc" };
    const link = new URL(linkOf(access, "https://a.example"));
    const kept = new Map<string, string>();
    const storage = {
      getItem: (k: string) => kept.get(k) ?? null,
      setItem: (k: string, v: string) => void kept.set(k, v),
    };
    expect(link.pathname).toBe("/scan");
    expect(readAccess(link.hash, storage)).toEqual(access);
  });
});
