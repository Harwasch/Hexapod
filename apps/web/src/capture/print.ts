/** The frame notice's luma print (tools/live/buildup/pairing.py), from RGBA pixels.
 *
 * A worker pairs each decoded video frame with its notice by this 32 x 18 grid of mean
 * luma, so the print must use the luma the browser's encoder makes from the canvas.
 * Chromium makes full-range BT.709, measured through a local LiveKit by regressing the
 * decoded luma on the canvas's RGB: 0.211 R + 0.715 G + 0.074 B + 0.05. Other engines
 * are not measured yet: they are taken to use libyuv's video-range BT.601. The notice
 * names which one (`color`), so a receiver can turn the pixels back into the right RGB.
 */
export const COLUMNS = 32,
  ROWS = 18;

export type Color = "bt709-full" | "bt601-video";

const LUMA: Record<Color, readonly [number, number, number, number]> = {
  "bt709-full": [0.2126, 0.7152, 0.0722, 0],
  "bt601-video": [66 / 256, 129 / 256, 25 / 256, 16],
};

/** What this browser's encoder makes of a canvas. iOS "Chrome" is WebKit (CriOS). */
export function encoderColor(agent: string = navigator.userAgent): Color {
  return /\b(Chrome|Chromium)\//.test(agent) ? "bt709-full" : "bt601-video";
}

export function lumaPrint(
  rgba: Uint8ClampedArray,
  width: number,
  height: number,
  color: Color,
): Uint8Array {
  const [red, green, blue, black] = LUMA[color];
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
      const luma = Math.round(red * r + green * g + blue * b + black);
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
