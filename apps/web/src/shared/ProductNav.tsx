import { PRODUCT_LINKS, type ProductPage } from "./product";

/**
 * The globe site's page links (`product.ts`), for its React pages. Apart from `ProductHeader`
 * because places use that header too, and must not carry a link to the globe site (sites.ts).
 */
export function ProductNav({ current }: { current: ProductPage }) {
  return (
    <nav className="product-bar__nav" aria-label="Pages">
      {PRODUCT_LINKS.map((link) => (
        <a
          key={link.id}
          className="product-bar__link"
          href={link.href}
          aria-current={link.id === current ? "page" : undefined}
        >
          {link.label}
        </a>
      ))}
    </nav>
  );
}
