import type { Block } from "./pack";

/**
 * Which blocks to show, read and drop. Plain numbers in and out: the phone app follows the same
 * rules, and both are held to the same cases (choose.test.ts).
 *
 * Every model starts as its first block, the whole scan coarse. The block whose error is largest
 * on this screen gives way to its children, again and again, until no error shows or the memory
 * is used. Blocks above a shown one stay in memory (about a third more), so a part can always
 * fall back at once and nothing is ever blank.
 */
export interface View {
  /** Eye in the model's frame. */
  eye: readonly [number, number, number];
  /** Frustum planes in the model's frame: inside is ax + by + cz + d >= 0. */
  planes: readonly (readonly [number, number, number, number])[];
  /** Screen pixels of one metre at one metre. */
  pixels: number;
}
export interface Model {
  blocks: readonly Block[];
  view: View;
  cost: (block: Block) => number;
  loaded: (id: number) => boolean;
}
export interface Pick {
  model: number;
  id: number;
}
export interface Choice {
  /** What should be in memory: what shows before what doesn't, most useful first, parents
   * before children. */
  want: Pick[];
  /** What to draw now, from what is loaded: covers each loaded model exactly once. */
  draw: Pick[];
  /** Error on screen of the worst block drawn that has sharper parts to come, pixels. */
  worst: number;
  /** Error on screen of the worst wanted block that memory holds back, pixels. */
  held: number;
}

/** Closer than this, a block's error is not magnified further, metres. */
const NEAREST = 0.3;
/** What is out of sight counts this much: read after what shows, and only if near. */
const UNSEEN = 0.2;
/** Detail already here is worth a bit more, so that two parts of equal use don't take turns. */
const HERE = 1.25;

export function distance(box: Block["box"], [x, y, z]: View["eye"]) {
  const dx = Math.max(box[0] - x, 0, x - box[3]);
  const dy = Math.max(box[1] - y, 0, y - box[4]);
  const dz = Math.max(box[2] - z, 0, z - box[5]);
  return Math.hypot(dx, dy, dz);
}
export function inSight(box: Block["box"], planes: View["planes"]) {
  return planes.every(
    ([a, b, c, d]) =>
      a * (a > 0 ? box[3] : box[0]) +
        b * (b > 0 ? box[4] : box[1]) +
        c * (c > 0 ? box[5] : box[2]) +
        d >=
      0,
  );
}
/** A block's error on this screen, pixels, less when out of sight. */
export function onScreen(block: Block, view: View) {
  const size = (block.error * view.pixels) / Math.max(NEAREST, distance(block.box, view.eye));
  return inSight(block.box, view.planes) ? size : size * UNSEEN;
}

interface Item extends Pick {
  size: number;
}
/** Largest first. */
class Heap {
  private items: Item[] = [];
  push(item: Item) {
    const a = this.items;
    let i = a.push(item) - 1;
    while (i > 0) {
      const up = (i - 1) >> 1;
      const parent = a[up];
      if (!parent || parent.size >= item.size) break;
      a[i] = parent;
      i = up;
    }
    a[i] = item;
  }
  pop() {
    const a = this.items;
    const top = a[0];
    const last = a.pop();
    if (!last || !a.length) return top;
    let i = 0;
    for (;;) {
      let next = 2 * i + 1;
      if (next >= a.length) break;
      if ((a[next + 1]?.size ?? -1) > (a[next]?.size ?? -1)) next++;
      const child = a[next];
      if (!child || child.size <= last.size) break;
      a[i] = child;
      i = next;
    }
    a[i] = last;
    return top;
  }
}

/** `target`: the error that may show, pixels. `room`: bytes for all the models together. */
export function choose(models: readonly Model[], room: number, target: number): Choice {
  const want: Pick[] = [];
  const open = new Heap();
  const refined = models.map(() => new Set<number>());
  let used = 0;
  let held = 0;
  const size = (model: Model, block: Block) => {
    const shown = onScreen(block, model.view);
    return block.children.length && block.children.every(model.loaded) ? shown * HERE : shown;
  };
  models.forEach((model, i) => {
    const root = model.blocks[0];
    if (!root) return;
    // The coarse whole always stands, whatever the room.
    used += model.cost(root);
    want.push({ model: i, id: 0 });
    open.push({ model: i, id: 0, size: size(model, root) });
  });
  for (let item = open.pop(); item && item.size > target; item = open.pop()) {
    const model = models[item.model];
    const children = (model?.blocks[item.id]?.children ?? []).flatMap((id) => {
      const child = model?.blocks[id];
      return child ? [child] : [];
    });
    if (!model || !children.length) continue;
    const more = children.reduce((sum, child) => sum + model.cost(child), 0);
    if (used + more > room) {
      held = Math.max(held, item.size);
      continue;
    }
    used += more;
    refined[item.model]?.add(item.id);
    for (const child of children
      .map((block) => ({ model: item.model, id: block.id, size: size(model, block) }))
      .sort((a, b) => b.size - a.size)) {
      want.push({ model: child.model, id: child.id });
      open.push(child);
    }
  }
  // A part out of sight must not keep one in sight waiting. A block holds its parts, so one in
  // sight never has its parent in the second half.
  const first: Pick[] = [];
  const later: Pick[] = [];
  for (const pick of want) {
    const model = models[pick.model];
    const block = model?.blocks[pick.id];
    const group = model?.blocks[block?.parent ?? -1];
    (pick.id === 0 || (model && group && inSight(group.box, model.view.planes))
      ? first
      : later
    ).push(pick);
  }
  let worst = 0;
  const draw: Pick[] = [];
  models.forEach((model, i) => {
    if (!model.loaded(0)) return;
    const stack = [0];
    for (let id = stack.pop(); id !== undefined; id = stack.pop()) {
      const children = model.blocks[id]?.children ?? [];
      if (children.length && refined[i]?.has(id) && children.every(model.loaded))
        stack.push(...children);
      else {
        draw.push({ model: i, id });
        const block = model.blocks[id];
        if (block && children.length && inSight(block.box, model.view.planes))
          worst = Math.max(worst, onScreen(block, model.view));
      }
    }
  });
  return { want: [...first, ...later], draw, held, worst };
}
