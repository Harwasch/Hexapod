/** Heights and positions of the line, in pixels, from closed (`e` 0) to opened (`e` 1). */
const DATES = 19;
const HEIGHT = 48;
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

export function geometry(rows: number, lanes: number, e: number) {
  const k = Math.max(1, lanes);
  // Closed: thin lines right on top of each other, every mark on one row above them.
  const pitch = Math.min(5, 16 / k);
  const lines = k * pitch;
  const top = rows ? 24 : 9;
  const closed = Math.max(HEIGHT, top + lines + DATES);
  const off = closed - (top + lines + DATES);
  // Opened: a row for each kind of mark, then a named row for each device.
  const lane = 24;
  const row = 27;
  const openTop = 14 + rows * row;
  const opened = openTop + k * lane + 4 + DATES;
  const y = (i: number) => mix(off + top + (i + 0.5) * pitch, openTop + (i + 1) * lane - 4, e);
  return {
    height: mix(closed, opened, e),
    closed,
    laneY: y,
    lane: mix(Math.max(1.5, pitch - 1), 6, e),
    middle: (y(0) + y(k - 1)) / 2,
    rowY: (i: number) => mix(off + 13, 12 + (i + 0.5) * row, e),
    box: [mix(off + top, openTop + 6, e), mix(off + top + lines, openTop + k * lane + 3, e)] as [
      number,
      number,
    ],
  };
}
export type Geometry = ReturnType<typeof geometry>;
