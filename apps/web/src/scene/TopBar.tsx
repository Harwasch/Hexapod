import type { ReactNode } from "react";
import { PRODUCT_NAME } from "@/shared/product";

/** No bar, only the name and the round buttons, over the place's colour. */
export function TopBar({ children }: { children?: ReactNode }) {
  return (
    <header className="bar" data-testid="product-bar">
      <a className="brand" href="scene.html">
        {PRODUCT_NAME}
      </a>
      <span className="gap-fill" />
      {children}
    </header>
  );
}
