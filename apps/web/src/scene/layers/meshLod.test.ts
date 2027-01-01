import { describe, expect, it } from "vitest";
import type { Element } from "../store";
import { buildCoverage, lodRows } from "./meshLod";

function element(id: string, version: number, change: Partial<Element> = {}) {
  const layer = id.startsWith("kf:") ? "photo" : id.startsWith("mesh:") ? "mesh" : "real";
  const at = { pose: [0, 0, 0, 0, 0, 0, 1], bounds: [0, 0, 0, 1, 1, 1] };
  return { id, version, layer, class: "x", evidenceRefs: [], ...at, ...change } as Element;
}
const model = (version: number, refs: string[]) =>
  element("real:s:lod0", version, {
    class: "mesh-lod",
    evidenceRefs: refs,
    lod: 0,
    url: "/m",
  });
const shown = (build: Element, others: Element[]) =>
  buildCoverage(lodRows([build]), [build, ...others]).live.map((e) => e.id);

describe("buildCoverage", () => {
  const before = [element("mesh:s:1", 10), element("kf:s:1", 11)];
  const during = [element("mesh:s:2", 25), element("kf:s:2", 26)];

  it("a build of the whole scan replaces everything before it", () => {
    expect(shown(model(40, ["s"]), [...before, ...during])).toEqual([]);
  });

  it("a build during the scan keeps what arrived while it was made, and every photo", () => {
    expect(shown(model(40, ["s", "through:20"]), [...before, ...during])).toEqual([
      "kf:s:1",
      "mesh:s:2",
      "kf:s:2",
    ]);
  });

  it("full photos read from the recording after its build add nothing to it", () => {
    const full = element("kf:s:full00001", 50, { source: "capture" });
    const other = element("kf:t:full00001", 51, { source: "capture" });
    expect(shown(model(40, ["s"]), [full, other])).toEqual(["kf:t:full00001"]);
    // A build made during the scan is repainted by every photo, these included.
    expect(shown(model(40, ["s", "through:20"]), [full])).toEqual(["kf:s:full00001"]);
  });
});
