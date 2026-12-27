import type { ReactNode } from "react";

import { PRODUCT_NAME } from "./product";

/**
 * The shared slim header (`product.ts`) as a React component: places, and the data console
 * with its page links (`ProductNav`). The gallery builds the console's markup with
 * `productHeader`; all are styled by `product.css`.
 */
export function ProductHeader({
  home = "scene.html",
  children,
}: {
  /** Where the name leads: the list of places, or the globe on the globe site's pages. */
  home?: string;
  children?: ReactNode;
}) {
  return (
    <header className="product-bar" data-testid="product-bar">
      <a className="product-bar__brand" href={home}>
        <span className="product-bar__mark" aria-hidden="true" />
        <span>{PRODUCT_NAME}</span>
      </a>
      {children}
    </header>
  );
}
