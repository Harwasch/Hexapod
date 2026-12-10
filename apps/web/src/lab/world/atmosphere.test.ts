import { ShaderChunk } from "three";
import { afterEach, describe, expect, it } from "vitest";

import { patchFogChunks } from "./atmosphere";

const chunks = ShaderChunk as unknown as Record<string, string>;
const taps = (chunk = "") => chunk.split(/vogelDiskSample\( \d, 5, phi \)/).length - 1;

describe("patchFogChunks", () => {
  let unpatch = () => undefined as void;
  afterEach(() => unpatch());

  it("widens PCF to the tier's taps, and leaves three's 5 alone", () => {
    const original = chunks.shadowmap_pars_fragment;
    unpatch = patchFogChunks(9);
    expect(chunks.shadowmap_pars_fragment).toContain("vogelDiskSample( i, 9, phi )");
    // The 2D getShadow's five unrolled taps are gone (the point-light one keeps its own).
    expect(taps(chunks.shadowmap_pars_fragment)).toBe(taps(original) - 5);
    unpatch();
    expect(chunks.shadowmap_pars_fragment).toBe(original);
    unpatch = patchFogChunks();
    expect(chunks.shadowmap_pars_fragment).toContain("vogelDiskSample( 4, 5, phi )");
  });

  it("fogs before the tone curve and grades after it", () => {
    unpatch = patchFogChunks();
    const tone = chunks.tonemapping_fragment ?? "";
    const fog = tone.indexOf("labApplyFog(");
    const curve = tone.indexOf("toneMapping( gl_FragColor.rgb )");
    const grade = tone.indexOf("mix(vec3(l), c,");
    expect(fog).toBeGreaterThan(-1);
    expect(curve).toBeGreaterThan(fog);
    expect(grade).toBeGreaterThan(curve);
  });
});
