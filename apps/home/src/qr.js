import { encode } from "uqr";

/** The QR code for `address`, as the <svg id="qr"> the page shows. */
export function qr(address) {
  const { data, size } = encode(address, { ecc: "M", border: 0 });
  let path = "";
  data.forEach((row, y) => {
    row.forEach((dark, x) => {
      if (dark) path += `M${x} ${y}h1v1h-1z`;
    });
  });
  return `<svg id="qr" viewBox="-4 -4 ${size + 8} ${size + 8}" shape-rendering="crispEdges" role="img" aria-label="QR code that opens the scanning page"><path d="${path}" fill="#0e0f0f"/></svg>`;
}
