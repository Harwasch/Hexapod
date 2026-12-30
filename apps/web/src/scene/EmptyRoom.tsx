import { useId } from "react";

export function EmptyRoom() {
  const light = useId();
  const dots = useId();
  return (
    <svg className="empty-room" viewBox="0 0 400 300" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id={light} x2=".3" y2="1">
          <stop stopColor="currentColor" stopOpacity=".34" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
        <pattern id={dots} width="5" height="5" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r=".65" fill="currentColor" />
        </pattern>
      </defs>
      <g stroke="currentColor" strokeOpacity=".65" strokeLinejoin="round">
        <path d="M57 90 205 32 343 90 343 204 195 273 57 205Z" fill={`url(#${light})`} />
        <path d="M57 205 205 145 343 204M205 32V145M85 115l74-30v55l-74 30ZM122 100v55M85 143l74-31" />
        <path d="M57 90 195 150 343 90M195 150v123" strokeDasharray="3 6" />
        <path
          d="M240 102l68 29v43l-68-29zM140 204l59-26 57 25-57 28zM140 204v16m116-17v16m-57 12v17"
          fill={`url(#${dots})`}
        />
      </g>
      <path d="M57 132 195 191 343 132v72l-148 69-138-68Z" fill={`url(#${light})`} />
      <path d="M57 132 195 191 343 132" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}
