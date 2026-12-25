/** Scale in the plane through the orbit target, perpendicular to the optical axis. */
export function scaleBar(distance: number, fovDegrees: number, height: number) {
  const perPixel = (2 * distance * Math.tan((fovDegrees * Math.PI) / 360)) / height;
  if (!Number.isFinite(perPixel) || perPixel <= 0) return null;
  const max = perPixel * 110;
  const unit = 10 ** Math.floor(Math.log10(max));
  const metres = unit * (max >= 5 * unit ? 5 : max >= 2 * unit ? 2 : 1);
  return {
    // Whole pixels: sub-pixel drift during an orbit would otherwise re-render it every frame.
    width: Math.round(metres / perPixel),
    label:
      metres < 1 ? String(Number((metres * 100).toPrecision(2))) + " cm" : String(metres) + " m",
  };
}
