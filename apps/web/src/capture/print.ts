/** The frame notice's luma print (tools/live/buildup/pairing.py), from RGBA pixels.
 *
 * A worker pairs each decoded video frame with its notice by this 32 x 18 grid of mean
 * luma. Browsers hand WebRTC RGB, which the encoder turns into video-range BT.601 luma
 * (libyuv's ARGBToI420), so the print uses the same formula on the pixels drawn for
 * that frame. Through VP8 the right notice scores about 0.2 against a match at 3.0.
 */
export const COLUMNS = 32,
  ROWS = 18;

export function lumaPrint(rgba: Uint8ClampedArray, width: number, height: number): Uint8Array {
  if (width < COLUMNS || height < ROWS || rgba.length < width * height * 4)
    throw Error("Image smaller than the print grid");
  const sums = new Float64Array(COLUMNS * ROWS),
    counts = new Uint32Array(COLUMNS * ROWS);
  // Cell edges as pairing.py draws them: index * size // count.
  const cell = (size: number, count: number) => {
    const out = new Uint16Array(size);
    for (let i = 0; i < count; i++)
      out.fill(i, Math.floor((i * size) / count), Math.floor(((i + 1) * size) / count));
    return out;
  };
  const column = cell(width, COLUMNS),
    rows = cell(height, ROWS);
  for (let y = 0; y < height; y++) {
    const row = (rows[y] ?? 0) * COLUMNS;
    for (let x = 0, i = y * width * 4; x < width; x++, i += 4) {
      const r = rgba[i] ?? 0,
        g = rgba[i + 1] ?? 0,
        b = rgba[i + 2] ?? 0;
      const luma = ((66 * r + 129 * g + 25 * b + 128) >> 8) + 16;
      const at = row + (column[x] ?? 0);
      sums[at] = (sums[at] ?? 0) + luma;
      counts[at] = (counts[at] ?? 0) + 1;
    }
  }
  return Uint8Array.from(sums, (sum, i) => Math.round(sum / (counts[i] ?? 1)));
}

export function printBase64(print: Uint8Array): string {
  let text = "";
  for (const byte of print) text += String.fromCharCode(byte);
  return btoa(text);
}
