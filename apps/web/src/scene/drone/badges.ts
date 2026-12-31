import type { Zone } from "./areas";

interface Pixel {
  x: number;
  y: number;
}
export type Label = Pixel & { half: number; rise: number };

// Anchor each label on an edge. Keep the perimeter near the viewer and
// the interior labels at the back, leaving room for the moving aircraft.
export function badge(
  points: Pixel[],
  width: number,
  height: number,
  half: number,
  taken: Label[],
  kind: Zone["kind"],
) {
  const edges = points.flatMap((p, i) => {
    const q = points[(i + 1) % points.length];
    if (!q) return [];
    return [{ x: (p.x + q.x) / 2, y: (p.y + q.y) / 2 }];
  });
  const perimeter = kind === "mayFly";
  edges.sort((a, b) => (perimeter ? b.y - a.y : a.y - b.y));
  // Adjacent patches can have close midpoints on a phone. Try corners
  // before omitting the label, keeping its anchor on the measured ring.
  for (const edge of [...edges, ...points]) {
    if (edge.x < 8 || edge.x > width - 8 || edge.y < 0 || edge.y > height || width < half * 2 + 12)
      continue;
    const x = Math.round(Math.min(width - half - 6, Math.max(half + 6, edge.x)));
    for (const dy of perimeter ? [13, 0, -13] : [-13, 0, 13]) {
      const y = Math.round(edge.y + dy);
      if (y < 18 || y > height - 18) continue;
      if (
        taken.some((l) => Math.abs(l.x - x) < l.half + half + 4 && Math.abs(l.y - y) < l.rise + 16)
      )
        continue;
      taken.push({ x, y, half, rise: 12 });
      return `translate(${x} ${y})`;
    }
  }
}
