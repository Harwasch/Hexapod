import { useLayoutEffect, useRef, type ReactNode } from "react";

/** Something that stands over the line at `x`, kept inside the page. */
export function Above({
  x,
  y = 0,
  className,
  children,
}: {
  x: number;
  y?: number;
  className: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const node = ref.current;
    const line = node?.closest<HTMLElement>(".track");
    const page = node?.closest<HTMLElement>("footer");
    if (!node || !line || !page) return;
    const half = node.offsetWidth / 2 + 8;
    const from = half - line.offsetLeft;
    const to = page.clientWidth - half - line.offsetLeft;
    node.style.left = String(Math.max(from, Math.min(to, x))) + "px";
  });
  return (
    <div
      ref={ref}
      className={"above " + className}
      style={{ bottom: `calc(100% + ${String(10 - y)}px)` }}
      onPointerDown={(event) => event.stopPropagation()}
    >
      {children}
    </div>
  );
}
