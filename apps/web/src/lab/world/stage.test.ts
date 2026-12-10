import { describe, expect, it } from "vitest";
import { chooseTier, dprFloor, LADDER, type TierEnvironment } from "./stage";

const iPhone: TierEnvironment = {
  gpu: "Apple GPU",
  touch: true,
  cores: 4,
  userAgent:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
};

describe("chooseTier", () => {
  it.each([
    ["iPhone with WebKit's limited core hint", iPhone, "mid"],
    ["software GPU on a phone", { ...iPhone, gpu: "ANGLE (SwiftShader Device)" }, "low"],
    [
      "old Mali despite ample CPU and RAM",
      { ...iPhone, gpu: "Mali-T880", cores: 8, memory: 8 },
      "low",
    ],
    ["old Adreno", { ...iPhone, gpu: "Adreno (TM) 530", cores: 8 }, "low"],
    ["old PowerVR", { ...iPhone, gpu: "PowerVR SGX 544", cores: 8 }, "low"],
    [
      "desktop Intel UHD",
      {
        ...iPhone,
        gpu: "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11)",
        touch: false,
        cores: 8,
      },
      "mid",
    ],
    [
      "WebKit desktop with limited cores",
      {
        ...iPhone,
        gpu: "Apple M2",
        touch: false,
        userAgent:
          "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15",
      },
      "high",
    ],
    [
      "modern Android with few cores",
      { ...iPhone, gpu: "Adreno (TM) 740", userAgent: "Android Chrome/130", memory: 8 },
      "low",
    ],
    ["low memory mobile", { ...iPhone, gpu: "Mali-G710", cores: 8, memory: 2 }, "low"],
  ] as const)("%s", (_name, env, expected) => {
    expect(chooseTier(env)).toBe(expected);
  });
});

describe("adaptive quality", () => {
  it("reduces density and shadows before pixel ratio", () => {
    expect(LADDER.slice(0, 3)).toEqual(["density", "density", "shadows"]);
    expect(LADDER.slice(3)).toEqual(["dpr", "dpr"]);
  });

  it.each(["mid", "high"] as const)("protects native resolution on %s", (tier) => {
    expect(dprFloor(tier, 1)).toBeGreaterThanOrEqual(1);
    for (const dpr of [2, 3]) {
      expect(dprFloor(tier, dpr)).toBeGreaterThanOrEqual(1.25);
      expect(dprFloor(tier, dpr)).toBeLessThanOrEqual(1.5);
    }
  });

  it.each([
    ["low", 3, 1],
    ["mid", 1.25, 1.25],
    ["mid", 3, 1.5],
    ["high", 3, 1.5],
  ] as const)("bounds the %s floor at device DPR %s", (tier, dpr, expected) => {
    expect(dprFloor(tier, dpr)).toBe(expected);
  });
});
