import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { choose, type Choice, type View } from "./choose";
import type { Block } from "./pack";

/**
 * The choices both viewers must make. The phone app keeps a copy of `cases.json` in its own
 * tests: change the rules here, write the file again (`CASES=write`), and copy it there.
 */
interface Case {
  models: { view: View; loaded: number[] }[];
  room: number;
  target: number;
  choice: Choice;
}
interface Cases {
  /** error, box and bytes of each block; a block's children follow from `parent`. */
  blocks: { parent: number; error: number; box: Block["box"]; bytes: number }[];
  cases: Case[];
}
const file = resolve("src/scene/blocks/cases.json");

let seed = 11;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const round = (v: number) => Math.round(v * 1000) / 1000;

function room(): Cases["blocks"] {
  const blocks: Cases["blocks"] = [
    { parent: -1, error: 0.02, box: [0, 0, 0, 6, 2.6, 4], bytes: 3_000_000 },
  ];
  for (let id = 0; id < blocks.length && blocks.length < 150; id++) {
    const { box, error } = blocks[id]!;
    if (id > 20 && random() < 0.3) continue;
    const x = round(box[0] + (box[3] - box[0]) * (0.35 + random() * 0.3));
    const z = round(box[2] + (box[5] - box[2]) * (0.35 + random() * 0.3));
    for (const [x0, x1] of [
      [box[0], x],
      [x, box[3]],
    ] as const)
      for (const [z0, z1] of [
        [box[2], z],
        [z, box[5]],
      ] as const)
        blocks.push({
          parent: id,
          error: error * (0.45 + random() * 0.1),
          box: [x0, box[1], z0, x1, box[4], z1],
          bytes: Math.round(1_000_000 + random() * 2_000_000),
        });
  }
  return blocks;
}
const asBlocks = (rows: Cases["blocks"]): Block[] =>
  rows.map((r, id) => ({
    id,
    parent: r.parent,
    children: rows.flatMap((c, i) => (c.parent === id ? [i] : [])),
    error: r.error,
    box: r.box,
    geometry: r.bytes,
    pictures: [],
    start: 0,
    length: 1,
  }));
function solve(blocks: Block[], c: Omit<Case, "choice">) {
  const models = c.models.map(({ view, loaded }) => {
    const have = new Set(loaded);
    return { blocks, view, cost: (b: Block) => b.geometry, loaded: (id: number) => have.has(id) };
  });
  return choose(models, c.room, c.target);
}
function make(): Cases {
  const rows = room();
  const blocks = asBlocks(rows);
  const cases = Array.from({ length: 16 }, (_, n) => {
    const view = (): View => {
      const turn = random() * 2 * Math.PI;
      const eye = [random() * 6, 0.5 + random() * 2, random() * 4] as const;
      // Two side planes of a 70 degree view along `turn`.
      const planes = [turn + 0.96, turn - 0.96].map((a) => {
        const [x, z] = [Math.cos(a), Math.sin(a)];
        return [x, 0, z, -(x * eye[0] + z * eye[2])] as const;
      });
      return { eye, planes, pixels: 1500 };
    };
    const models = Array.from({ length: n % 4 === 3 ? 2 : 1 }, () => {
      const loaded = new Set<number>(n ? [0] : []);
      for (const b of blocks) if (loaded.has(b.parent) && random() < 0.8) loaded.add(b.id);
      return { view: view(), loaded: [...loaded] };
    });
    const c = { models, room: [80e6, 150e6, 1e9][n % 3]!, target: n % 2 ? 2 : 1 };
    return { ...c, choice: solve(blocks, c) };
  });
  return { blocks: rows, cases };
}

it("chooses as the shared cases say", () => {
  if (process.env.CASES === "write" || !existsSync(file))
    writeFileSync(file, JSON.stringify(make()));
  const { blocks: rows, cases } = JSON.parse(readFileSync(file, "utf8")) as Cases;
  const blocks = asBlocks(rows);
  for (const { choice, ...c } of cases) {
    const made = solve(blocks, c);
    expect(made.want).toEqual(choice.want);
    expect(made.draw).toEqual(choice.draw);
    expect(made.held).toBeCloseTo(choice.held, 6);
    expect(made.worst).toBeCloseTo(choice.worst, 6);
  }
  // The file says something: memory short in some, ample in others.
  expect(cases.some((c) => c.choice.held > c.target)).toBe(true);
  expect(cases.some((c) => c.choice.held === 0 && c.choice.want.length > 20)).toBe(true);
});
