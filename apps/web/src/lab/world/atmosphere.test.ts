import { InstancedMesh, Matrix4, ShaderChunk, Vector3 } from "three";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { CONTACT_OCCLUDER, patchFogChunks } from "./atmosphere";
import { makePlan, roverAt, type RoverState } from "./plan";
import { buildRover, FOOT_R, gaitAt, makeGait } from "./rover";
import { heightAt } from "./terrain";

const chunks = ShaderChunk as unknown as Record<string, string>;
const taps = (chunk = "") => chunk.split(/vogelDiskSample\( \d, 5, phi \)/).length - 1;

describe("patchFogChunks", () => {
  let unpatch: () => void = () => undefined;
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

  it("shades contact before the fog and grades after the tone curve", () => {
    unpatch = patchFogChunks();
    const tone = chunks.tonemapping_fragment ?? "";
    const contact = tone.indexOf("labContact(vFogWorld, fogColor)");
    const fog = tone.indexOf("labApplyFog(");
    const curve = tone.indexOf("toneMapping( gl_FragColor.rgb )");
    const grade = tone.indexOf("mix(vec3(l), c,");
    expect(contact).toBeGreaterThan(-1);
    expect(fog).toBeGreaterThan(contact);
    expect(curve).toBeGreaterThan(fog);
    expect(grade).toBeGreaterThan(curve);
    expect(chunks.fog_pars_fragment).toContain("float labContact(");
  });
});

describe("rover contact shade", () => {
  beforeAll(() => {
    // jsdom has no 2D canvas; the rover skips its decals without one.
    HTMLCanvasElement.prototype.getContext = (() =>
      null) as typeof HTMLCanvasElement.prototype.getContext;
  });

  it("hangs the occluder at the body and puts a disc on the ground under each planted foot", () => {
    const rover = buildRover("mid");
    const plan = makePlan();
    const state = {} as RoverState;
    const gait = makeGait();
    const discs = rover.object.getObjectByName("foot-contact");
    expect(discs).toBeInstanceOf(InstancedMesh);
    const mesh = discs as InstancedMesh;
    expect(mesh.count).toBe(6);
    const at = new Vector3();
    const m = new Matrix4();
    for (const t of [3, 20.4, 61.7]) {
      roverAt(plan, t, state);
      rover.update(state, plan, t, 0);
      rover.object.updateMatrixWorld(true);
      const occluder = rover.object.getObjectByName(CONTACT_OCCLUDER);
      expect(occluder).toBeDefined();
      occluder?.getWorldPosition(at);
      expect(at.y - heightAt(at.x, at.z)).toBeGreaterThan(0.1);
      gaitAt(plan, t, gait);
      gait.feet.forEach((foot, i) => {
        mesh.getMatrixAt(i, m);
        // The instance matrix undoes the rover's own transform: world space.
        m.premultiply(mesh.matrixWorld);
        at.setFromMatrixPosition(m);
        const lifted = foot.pos.y - FOOT_R - heightAt(foot.pos.x, foot.pos.z);
        const radius = new Vector3().setFromMatrixColumn(m, 0).length();
        if (lifted < 0.005) {
          expect(Math.hypot(at.x - foot.pos.x, at.z - foot.pos.z)).toBeLessThan(1e-4);
          expect(at.y - heightAt(at.x, at.z)).toBeCloseTo(0.012, 3);
          expect(radius).toBeGreaterThan(0.07);
        }
        if (lifted > 0.07) expect(radius).toBeLessThan(1e-6);
      });
    }
  });
});
