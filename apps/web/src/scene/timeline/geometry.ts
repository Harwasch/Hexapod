/** Heights and positions of the line, in pixels, from closed (`e` 0) to opened (`e` 1). */
const DATES = 19;
const HEIGHT = 44;
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

export function geometry(rows: number, lanes: number, e: number) {
  const k = Math.max(1, lanes);
  const closed = HEIGHT;
  // Opened: a row for each kind of mark, then a named row for each device.
  const lane = 24;
  const row = 27;
  const openTop = 14 + rows * row;
  const opened = openTop + k * lane + 4 + DATES;
  const y = (i: number) => mix(32, openTop + (i + 1) * lane - 4, e);
  return {
    height: mix(closed, opened, e),
    closed,
    laneY: y,
    lane: mix(2, 6, e),
    middle: (y(0) + y(k - 1)) / 2,
    rowY: (i: number) => mix(32, 12 + (i + 0.5) * row, e),
    box: [mix(19, openTop + 6, e), mix(40, openTop + k * lane + 3, e)] as [number, number],
  };
}
export type Geometry = ReturnType<typeof geometry>;
