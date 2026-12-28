import { useEffect, useRef, useState } from "react";

/** 0 to 1 and back, eased, following `open`. At once where the person asked for less motion. */
export function useGrow(open: boolean) {
  const to = open ? 1 : 0;
  const [e, setE] = useState<number>(to);
  const value = useRef<number>(to);
  useEffect(() => {
    if (value.current === to) return;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    let last = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const k = 1 - Math.exp((-Math.max(0, now - last) / 1000) * 13);
      last = now;
      const next = value.current + (to - value.current) * k;
      value.current = still || Math.abs(next - to) < 0.004 ? to : next;
      setE(value.current);
      if (value.current !== to) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [to]);
  return e;
}
