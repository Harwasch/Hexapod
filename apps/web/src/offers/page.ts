import { brand, brandStyles } from "../brand";
import { money, offerPrices, type OfferPage, type OfferSlug } from "./config";
import { storyHead, storyStage } from "../lab/engine/markup";
import { restoration } from "../lab/usecases/restoration";
import { miniScene, scene } from "./scenes";

/**
 * Offer pages. Harrison's rule: no subtitles, intros, captions or explainer sentences. Each screen
 * has one short headline; everything else is a drawing, a number, a label, a button or a form field.
 * The only sentences live inside the collapsed FAQ.
 */
const headlines: Record<OfferPage, string> = {
  offers: "Pick your ground.",
  restoration: restoration.headline,
  "zone-0": "Five feet. Kept clear.",
};

const descriptions: Record<OfferPage, string> = {
  offers:
    "Planned 2027 field services: invasive follow-up for restoration contractors and Zone 0 care for homeowners. Reserve with no payment.",
  restoration:
    "Year-2+ invasive follow-up sweeps for restoration contractors. Hand-pull and cut, no herbicide, a mapped record of every pass. Reserve a 2027 slot.",
  "zone-0":
    "The first five feet around your home kept clear through the year, with a dated record of each visit. Bay Area first, 2027.",
};

export const escape = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");

export const mark = `<svg class="mark" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 2.5 20.5 7.3v9.4L12 21.5l-8.5-4.8V7.3Z"/><path d="M12 7v10M7.6 9.6l8.8 4.8M16.4 9.6l-8.8 4.8"/></svg>`;

/** One stroke family for every pictogram: 24 px grid, 1.75 px, currentColor. */
const icons = {
  noSpray: `<path d="M12 3.5c3 4 5 6.8 5 9.5a5 5 0 0 1-10 0c0-2.7 2-5.5 5-9.5Z"/><path d="M4 20 20 4"/>`,
  crew: `<circle cx="16.5" cy="5" r="2"/><path d="M16.5 8v6l-2 6M16.5 14l2 6M16.5 10l-3.5 3"/><rect x="2.5" y="13" width="9" height="4.5" rx="1"/><circle cx="4.5" cy="19.5" r="1.5"/><circle cx="9.5" cy="19.5" r="1.5"/>`,
  regrow: `<path d="M12 20v-7M12 15c-4 0-5-3-5-5 3 0 5 1.5 5 5ZM12 13c0-4 2-6 5-6 0 3-1.5 6-5 6Z"/><path d="M4 20h16"/>`,
  ring: `<rect x="3" y="3" width="18" height="18" rx="4" stroke-dasharray="3 2.4"/><path d="M8.5 15.5v-4.2L12 8.5l3.5 2.8v4.2Z"/>`,
  visits: `<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M8 3v4M16 3v4M7.5 14h2M11 14h2M14.5 14h2"/>`,
  record: `<path d="M6 3.5h9l3.5 3.5v13.5H6Z"/><path d="M14.5 3.5V7.5h4M9 13l2 2 4-4.5"/>`,
};

const icon = (name: keyof typeof icons) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${icons[name]}</svg>`;

function header(page: OfferPage): string {
  // Over a 3D story the header floats on the stage: the wordmark and Reserve only.
  const over = page === "restoration";
  const right =
    page === "offers"
      ? `<span class="season">2027</span>`
      : `${over ? "" : `<a class="nav-link" data-offer-link href="/offers">All offers</a>`}<a class="nav-cta" href="#reserve">Reserve</a>`;
  return `<a class="skip-link" href="#main">Skip to content</a><header class="site-header${over ? " is-over" : ""}"><a class="wordmark" href="/landing.html" translate="no">${mark}<span>${escape(brand.wordmark)}</span></a><nav aria-label="Offers">${right}</nav></header>`;
}

function footer(): string {
  return `<footer class="site-footer"><a class="wordmark" href="/landing.html" translate="no">${mark}<span>${escape(brand.wordmark)}</span></a><a data-offer-link href="/offers">All offers</a></footer>`;
}

function index(): string {
  const offerLink = (slug: OfferSlug, title: string, who: string, price: string) =>
    `<a class="offer-link offer-${slug}" data-offer-link href="/offers/${slug}">${miniScene(slug)}<span class="offer-who">${who}</span><h2>${title}</h2><span class="offer-price">${price}</span><svg class="go" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12h14M13 6l6 6-6 6"/></svg></a>`;
  return `<main id="main" class="index">
    <h1>${headlines.offers}</h1>
    <div class="offer-list">
      ${offerLink("restoration", "Invasive follow-up", "Restoration contractors", `from <b>${money(offerPrices.restoration.light)}</b> / acre-pass`)}
      ${offerLink("zone-0", "Zone 0 home care", "Bay Area homeowners", `<b>${money(offerPrices.zone0.annual)}</b> / year`)}
    </div>
    <section class="coming" aria-labelledby="coming-title"><h2 id="coming-title">Coming 2027</h2><ul>${["HOA fuel zones", "Utility rights-of-way", "Land-trust monitoring"].map((title) => `<li><svg class="pin" viewBox="0 0 12 20" aria-hidden="true" focusable="false"><path d="M2 19V2"/><path class="pin-flag" d="M2 2l9 2.4L2 7Z"/></svg>${title}</li>`).join("")}</ul></section>
  </main>`;
}

interface OfferDetail {
  facts: [keyof typeof icons, string][];
  recordTitle: string;
  faq: [string, string][];
}

const details: Record<OfferSlug, OfferDetail> = {
  restoration: {
    facts: [
      ["regrow", "Year 2+ treated sites"],
      ["noSpray", "Hand-pull and cut, no herbicide"],
      ["crew", "Field crew + teleoperated carrier"],
    ],
    recordTitle: "Proof with every pass.",
    faq: [
      [
        "Who does the work in 2027?",
        "Our field crew, supported by a teleoperated robot carrier. Robots take over more of each pass only as they prove out. We are not offering autonomous field work today.",
      ],
      [
        "Is this an initial clearance service?",
        "No. This offer is for year-2+ follow-up on already treated invasive sites, such as French broom seedlings. Tell us the species, density and access; we’ll confirm whether the site is a fit.",
      ],
      [
        "What counts as an acre-pass?",
        "One sweep of one acre. Density sets the test rate; repeat passes are priced separately. We’ll agree scope and a quote before you commit.",
      ],
      [
        "What is in the record?",
        "A before/after map of the swept area, plant counts and photos from each pass, ready to attach to your invoice or report. The record shown on this page is an illustration.",
      ],
      [
        "What does a reservation mean?",
        "It records your interest at these test prices. We’ll contact you about site fit and a possible 2027 slot. It is not a confirmed booking, contract or payment.",
      ],
    ],
  },
  "zone-0": {
    facts: [
      ["ring", "The first 5 ft around your home"],
      ["visits", "Setup + 2 upkeep visits a year"],
      ["crew", "Field crew + teleoperated carrier"],
    ],
    recordTitle: "A dated record, every visit.",
    faq: [
      [
        "What is Zone 0?",
        'California’s Zone 0 rules concern the ember-resistant area within five feet of a structure. Requirements and timing depend on the property and local rules. See the <a href="https://bof.fire.ca.gov/projects-and-programs/defensible-space-zones-0-1-and-2" rel="noreferrer">California Board of Forestry’s guidance</a> and check with your local fire authority.',
      ],
      [
        "Does the record guarantee approval or a discount?",
        "No. It documents the work and is designed to support inspections. We do not promise regulatory approval, an insurance discount or protection from wildfire.",
      ],
      [
        "What is included in the annual price?",
        "One setup visit, two upkeep visits and a dated record after each. We confirm property fit and scope before booking. Building repairs, major landscaping and continuous maintenance are not included.",
      ],
      [
        "Where and when will you work?",
        "The planned 2027 service area starts in the Bay Area. The crew leads the work, with a teleoperated robot carrier where suitable. Your reservation helps us plan the route; it does not guarantee a slot.",
      ],
      [
        "What does a reservation mean?",
        "It records your interest at this test price. We’ll contact you about fit and timing. It is not a confirmed booking, contract or payment.",
      ],
    ],
  },
};

/** The deliverable, drawn: an example record sheet. Labels and numbers only. */
function record(slug: OfferSlug): string {
  const map = (after: boolean) => {
    const next = (
      (seed) => () =>
        (seed = (seed * 9301 + 49297) % 233280) / 233280
    )(after ? 4 : 4);
    const marks = Array.from({ length: 18 }, () => {
      const x = Math.round(14 + next() * 112);
      const y = Math.round(14 + next() * 62);
      return after
        ? `<circle class="rec-dot" cx="${x}" cy="${y}" r="2.6"/>`
        : `<path class="rec-flag" d="M${x} ${y}v-9l7 2-7 3"/>`;
    }).join("");
    return `<svg viewBox="0 0 140 90" aria-hidden="true" focusable="false"><path class="rec-plot" d="M8 12 130 6 134 84 6 86Z"/>${marks}</svg>`;
  };
  const zoneMap = (after: boolean) =>
    `<svg viewBox="0 0 140 90" aria-hidden="true" focusable="false"><rect class="rec-ring" x="22" y="10" width="96" height="70" rx="10"/><rect class="rec-roof" x="42" y="24" width="56" height="42"/>${
      after
        ? ""
        : Array.from({ length: 12 }, (_, i) => {
            const a = (i / 12) * Math.PI * 2;
            return `<circle class="rec-litter" cx="${Math.round(70 + Math.cos(a) * 40)}" cy="${Math.round(45 + Math.sin(a) * 29)}" r="2.6"/>`;
          }).join("")
    }</svg>`;
  const draw = slug === "restoration" ? map : zoneMap;
  const numbers =
    slug === "restoration"
      ? `<div><dt>Plants removed</dt><dd>412</dd></div><div><dt>Area swept</dt><dd>3.2 ac</dd></div><div><dt>Pass</dt><dd>2 of 3</dd></div>`
      : `<div><dt>Ring cleared</dt><dd>5 ft</dd></div><div><dt>Visit</dt><dd>1 of 3</dd></div>`;
  return `<section class="record" aria-labelledby="record-title"><h2 id="record-title">${details[slug].recordTitle}</h2>
    <div class="sheet"><div class="sheet-head"><span class="sheet-tag">Example record</span><span>May 14, 2027</span></div>
      <div class="sheet-maps"><figure>${draw(false)}<figcaption>Before</figcaption></figure><figure>${draw(true)}<figcaption>After</figcaption></figure></div>
      <dl class="sheet-numbers">${numbers}</dl>
      <div class="sheet-photos" aria-hidden="true">${[0, 1, 2].map((i) => `<svg viewBox="0 0 60 44" focusable="false"><rect width="60" height="44" rx="4"/><path d="M0 ${30 + i * 2}C14 ${22 + i * 3} 30 ${34 - i * 2} 60 ${24 + i}V44H0Z"/></svg>`).join("")}<span>Photos</span></div>
    </div></section>`;
}

export function pricing(slug: OfferSlug): string {
  const p = offerPrices.restoration;
  const body =
    slug === "restoration"
      ? `<h2 id="price-title">Priced by the acre-pass.</h2>
      <table class="rates"><caption class="sr-only">Test prices per acre-pass, by plant density</caption><thead><tr><th scope="col">Density</th><th scope="col">Plants / acre</th><th scope="col">Per acre-pass</th></tr></thead><tbody>
        <tr><th scope="row">Light</th><td>&lt;&nbsp;1,000</td><td class="num">${money(p.light)}</td></tr>
        <tr><th scope="row">Medium</th><td>1,000–5,000</td><td class="num">${money(p.medium)}</td></tr>
        <tr><th scope="row">Heavy</th><td>&gt;&nbsp;5,000</td><td class="num quoted">Quoted</td></tr></tbody></table>
      <div class="pilot"><span class="pilot-tag">2027 pilot</span><span class="pilot-size">${p.pilotAcres}&nbsp;acres</span><span class="pilot-price">≈&nbsp;${money(p.pilot)}</span></div>`
      : `<h2 id="price-title"><span class="big-price">${money(offerPrices.zone0.annual)}</span> a year.</h2>
      <ol class="visits"><li><span class="visit-dot"></span>Setup visit</li><li><span class="visit-dot"></span>Upkeep visit</li><li><span class="visit-dot"></span>Upkeep visit</li><li><span class="visit-dot is-record"></span>Record after each</li></ol>
      <p class="area">${icon("ring")}Bay Area first</p>`;
  return `<section class="price" id="pricing" aria-labelledby="price-title">${body}<p class="terms"><span>Test price${slug === "restoration" ? "s" : ""}, 2027</span><span>No payment</span><span>No deposit</span></p></section>`;
}

function field(id: string, label: string, type = "text", extra = "", required = true): string {
  return `<div class="field"><label for="${id}">${label}${required ? "" : " <small>optional</small>"}</label><input id="${id}" data-field="${id}" type="${type}" ${required ? "required" : ""} ${extra}></div>`;
}

function select(id: string, label: string, options: string[], chosen: string): string {
  return `<div class="field"><label for="${id}">${label}</label><select id="${id}" data-field="${id}" required>${options.map((o) => `<option${o === chosen ? " selected" : ""}>${o}</option>`).join("")}</select></div>`;
}

function reservation(slug: OfferSlug): string {
  const roles =
    slug === "restoration"
      ? ["Restoration contractor", "Habitat contractor", "Land manager", "Other"]
      : ["Homeowner", "Property manager", "Other"];
  return `<section class="reserve" id="reserve" aria-labelledby="reserve-title"><h2 id="reserve-title">Reserve a 2027 slot.</h2>
    <form id="reservation-form" aria-label="Reserve a 2027 slot" novalidate><div class="form-grid">
      ${field("name", "Name", "text", 'autocomplete="name" maxlength="200" enterkeyhint="next"')}
      ${field("email", "Email", "email", 'autocomplete="email" inputmode="email" maxlength="254" spellcheck="false" autocapitalize="off" enterkeyhint="next"')}
      ${select("role", "Your role", roles, roles[0] ?? "")}
      ${field("organisation", "Organisation", "text", 'autocomplete="organization" maxlength="200" enterkeyhint="next"', false)}
      ${field("siteLocation", slug === "restoration" ? "Site (city or county)" : "County", "text", `${slug === "zone-0" ? 'autocomplete="address-level2" ' : ""}maxlength="200" enterkeyhint="next"`)}
      ${slug === "restoration" ? field("approxAcres", "Acres, roughly", "text", 'inputmode="decimal" pattern="[0-9]+([.][0-9]+)?" maxlength="9" enterkeyhint="next"') : field("homeCity", "Home city", "text", 'autocomplete="address-level2" maxlength="120" enterkeyhint="next"')}
      ${select("timing", "When", ["Flexible in 2027", "Spring 2027", "Summer 2027", "Fall 2027"], "Flexible in 2027")}
      <div class="field wide"><label for="notes">Notes <small>optional</small></label><textarea id="notes" data-field="notes" rows="2" maxlength="3000" placeholder="${slug === "restoration" ? "Species, last treatment, access…" : "Gates, pets, access…"}"></textarea></div>
    </div><div class="honey" aria-hidden="true"><label for="website">Website</label><input id="website" data-field="website" tabindex="-1" autocomplete="off" maxlength="500"></div>
    <button class="submit" type="submit" disabled>Reserve a 2027 slot</button>
    <p id="form-status" role="status" aria-live="polite" tabindex="-1"></p><noscript><p>Turn on JavaScript to send a reservation. Nothing has been sent.</p></noscript></form></section>`;
}

function offer(slug: OfferSlug): string {
  const d = details[slug];
  const price =
    slug === "restoration"
      ? `from ${money(offerPrices.restoration.light)}`
      : `${money(offerPrices.zone0.annual)} / yr`;
  return `<main id="main" class="offer offer-page-${slug}">
    ${slug === "restoration" ? storyStage(restoration) : `<section class="hero"><h1>${headlines[slug].replace(". ", ". <br>")}</h1>${scene("zone-0")}</section>`}
    <ul class="facts">${d.facts.map(([name, label]) => `<li>${icon(name)}${label}</li>`).join("")}</ul>
    ${record(slug)}${pricing(slug)}${reservation(slug)}
    <section class="faq" aria-labelledby="faq-title"><h2 id="faq-title">Questions</h2>${d.faq.map(([q, a]) => `<details><summary>${q}<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg></summary><p>${a}</p></details>`).join("")}</section>
  </main>
  <a class="dock" href="#reserve" data-dock><span>Reserve a 2027 slot</span><span class="dock-price">${price}</span></a>`;
}

/** Rendered by Vite in dev/build and by the offline preview writer; no browser or API needed. */
export function renderPage(page: OfferPage): string {
  return `${header(page)}${page === "offers" ? index() : offer(page)}${footer()}`;
}

/** Preloaded so the display face is ready for the first paint; the fallback is metric-matched. */
const head = `<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="preload" href="/fonts/bricolage-grotesque-latin.woff2" as="font" type="font/woff2" crossorigin><meta name="theme-color" content="${brand.tokens.grass}">`;

export function offerDocument(html: string): string {
  const match = /data-offer-page="(offers|restoration|zone-0)"/.exec(html);
  if (!match) return html;
  const page = match[1] as OfferPage;
  return html
    .replace("<!-- offer-content -->", renderPage(page))
    .replace(
      "<!-- brand-style -->",
      `${head}${page === "restoration" ? storyHead(restoration) : ""}<style>:root{${brandStyles}}</style>`,
    )
    .replace(
      /<meta\s+name="description"\s+content="[^"]*"\s*\/?>/,
      `<meta name="description" content="${escape(descriptions[page])}" />`,
    )
    .replace(
      "<title>Field services</title>",
      `<title>${escape(headlines[page])} | ${escape(brand.name)}</title>`,
    );
}
