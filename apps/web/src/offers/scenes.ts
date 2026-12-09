import type { OfferSlug } from "./config";

const contours = Array.from({ length: 12 }, (_, i) => {
  const y = 110 + i * 27;
  return `<path d="M-60 ${y + 80} Q120 ${y - 110} 300 ${y} T720 ${y - 60}"/>`;
}).join("");

const plants = Array.from({ length: 32 }, (_, i) => {
  const x = 100 + (i % 8) * 60 + (Math.floor(i / 8) % 2) * 16;
  const y = 178 + Math.floor(i / 8) * 52 - Math.sin(i % 8) * 12;
  return `<g transform="translate(${x} ${y})"><g class="seedling" style="--delay:${(x / 640) * 6}s"><path d="M0 8V-12M0 0Q-15 0-12-14Q0-12 0-2M0-5Q13-6 12-19Q0-18 0-7"/><circle cx="0" cy="11" r="2"/></g><circle class="mapped-point" cx="0" cy="9" r="3" style="--delay:${(x / 640) * 6}s"/></g>`;
}).join("");

function hillside(): string {
  return `<svg class="job-art" viewBox="0 0 640 480" role="img" aria-labelledby="scene-title scene-desc">
    <title id="scene-title">A follow-up sweep across a hillside</title><desc id="scene-desc">Simulated illustration: seedlings clear in sequence as a measured map fills in behind the field crew.</desc>
    <defs><clipPath id="plot"><path d="M88 160L451 97L576 332L205 412L66 300Z"/></clipPath><pattern id="map-grid" width="26" height="26" patternUnits="userSpaceOnUse"><path d="M26 0H0V26" fill="none" stroke="currentColor" stroke-width=".65"/></pattern></defs>
    <g class="contours">${contours}</g>
    <path class="plot" d="M88 160L451 97L576 332L205 412L66 300Z"/>
    <g clip-path="url(#plot)"><g class="survey-fill"><rect x="50" y="80" width="550" height="350" fill="url(#map-grid)"/><rect class="map-wash" x="50" y="80" width="550" height="350"/></g>${plants}<path class="sweep-line" d="M80 80V430"/></g>
    <g class="crew" transform="translate(324 283)"><ellipse cy="22" rx="27" ry="8" class="shadow"/><path class="carrier" d="M-26 2L1-8L26 5L0 17Z"/><path d="M-20 7L-28 19M19 8L29 20M-6 14L-8 27" class="legs"/><circle class="person" cx="39" cy="-19" r="7"/><path class="legs" d="M39-9V10M39-3L24 5M39 10L31 27M39 10L49 24"/></g>
    <g class="map-label"><path d="M488 126H550V90"/><text x="474" y="76">TREATED SITE / YEAR 2+</text></g>
    <text x="38" y="450" class="svg-note">FIELD CREW + TELEOPERATED CARRIER</text>
    <g class="north"><path d="M596 408V382M589 391L596 382L603 391"/><text x="592" y="427">N</text></g>
  </svg>`;
}

function home(): string {
  const debris = Array.from({ length: 22 }, (_, i) => {
    const angle = (i / 22) * Math.PI * 2;
    const x = 320 + Math.cos(angle) * 177;
    const y = 245 + Math.sin(angle) * 140;
    return `<g transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${i * 33})"><path class="litter" style="--delay:${i * 0.22}s" d="M-5 0Q0-13 6-8Q11 1 0 10Z"/></g>`;
  }).join("");
  return `<svg class="job-art" viewBox="0 0 640 480" role="img" aria-labelledby="scene-title scene-desc">
    <title id="scene-title">Five feet of care around a home</title><desc id="scene-desc">Simulated plan view: dry leaves clear from the five-foot ring around a house, followed by an example dated record.</desc>
    <defs><pattern id="gravel" width="18" height="18" patternUnits="userSpaceOnUse"><circle cx="3" cy="4" r="1" fill="currentColor"/><circle cx="12" cy="13" r=".8" fill="currentColor"/></pattern></defs>
    <path class="garden-path" d="M0 370Q112 300 123 151T82-30M640 80Q510 95 526 275T553 500"/>
    <g class="garden"><circle cx="85" cy="69" r="33"/><circle cx="64" cy="97" r="26"/><circle cx="112" cy="96" r="30"/><circle cx="563" cy="377" r="36"/><circle cx="592" cy="402" r="29"/><circle cx="543" cy="411" r="27"/></g>
    <rect class="zone-ring" x="118" y="83" width="404" height="322" rx="20"/><rect class="gravel" x="118" y="83" width="404" height="322" rx="20" fill="url(#gravel)"/>
    ${debris}
    <rect class="house-shadow" x="179" y="145" width="292" height="216"/><path class="roof" d="M173 136H467V352H173Z"/><path class="roof-shade" d="M320 165L467 136V352L320 321Z"/><path class="roof-lines" d="M173 136L320 165V321L173 352M320 165L467 136M320 321L467 352"/>
    <rect class="chimney" x="235" y="176" width="28" height="36"/><text x="270" y="265" class="home-label">YOUR HOME</text>
    <path class="dimension" d="M120 62H173M120 55V69M173 55V69"/><text x="132" y="47" class="svg-note">5 FT</text>
    <g class="record-stamp"><rect x="350" y="364" width="236" height="77" rx="5"/><circle cx="377" cy="393" r="11"/><path d="M371 393L376 398L384 387"/><text x="400" y="391">PASS RECORDED</text><text x="400" y="413" class="stamp-date">EXAMPLE · 14 MAY 2027</text></g>
    <text x="35" y="451" class="svg-note">ILLUSTRATIVE PLAN / NOT TO SCALE</text>
  </svg>`;
}

export function scene(slug: OfferSlug, compact = false): string {
  // Each page mounts one hero; cards use small independent icons rather than duplicate SVG ids.
  return `<figure class="scene ${slug === "zone-0" ? "home-scene" : ""} ${compact ? "compact" : ""}">
    <div class="scene-top"><span><i></i> ${slug === "restoration" ? "FOLLOW-UP / FIELD NOTES" : "ZONE 0 / HOME PERIMETER"}</span><span>2027</span></div>
    ${slug === "restoration" ? hillside() : home()}
    <div class="scene-bottom">${slug === "restoration" ? `<div class="metric"><span class="counter-window" aria-hidden="true"><span class="counter-reel">0.0<br>0.2<br>0.4<br>0.6<br>0.8<br>1.0</span></span><span>acre mapped</span></div><div class="metric"><span class="counter-window" aria-hidden="true"><span class="counter-reel">000<br>024<br>048<br>072<br>096<br>120</span></span><span>plants recorded</span></div>` : `<div class="metric"><strong>05 ft</strong><span>around your home</span></div><div class="metric"><strong>03 visits</strong><span>one annual plan</span></div>`}</div>
    <figcaption><span>Simulated illustration${slug === "restoration" ? " · example counts" : ""}</span><button type="button" class="motion-toggle">Pause animation</button></figcaption>
  </figure>`;
}
