import { brand, brandStyles } from "../brand";
import { money, offerPrices, type OfferPage, type OfferSlug } from "./config";
import { scene } from "./scenes";

const titles: Record<OfferPage, string> = {
  offers: "Good work. On the ground.",
  restoration: "Keep the comeback native.",
  "zone-0": "A little space. A lot of care.",
};

const escape = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");

const mark = `<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 3L27 10V22L16 29L5 22V10Z"/><path d="M16 9V23M10 12L16 16L22 12M10 20L16 16L22 20"/></svg>`;

function header(page: OfferPage): string {
  return `<a class="skip-link" href="#main">Skip to content</a><header class="site-header"><a class="wordmark" href="/landing.html" aria-label="${escape(brand.name)} home">${mark}${escape(brand.wordmark)}</a><nav aria-label="Offers"><a data-offer-link href="/offers" ${page === "offers" ? 'aria-current="page"' : ""}>Field services</a><span class="season">Bookings for 2027 <i></i></span></nav></header>`;
}

function footer(): string {
  return `<footer class="site-footer"><a class="wordmark" href="/landing.html">${mark}${escape(brand.wordmark)}</a><p>Care for the ground. Keep a record.</p><a data-offer-link href="/offers">All field services <span aria-hidden="true">↗</span></a></footer>`;
}

function icon(kind: "leaf" | "home" | "line"): string {
  return `<svg class="card-icon" viewBox="0 0 100 90" aria-hidden="true">${kind === "leaf" ? '<path d="M50 77V34M50 58C15 58 20 15 20 15S55 15 50 58M50 45C78 46 83 9 83 9S48 8 50 45"/><path class="icon-ground" d="M8 79Q50 65 92 79"/>' : kind === "home" ? '<rect class="icon-ground" x="8" y="8" width="84" height="74" rx="12"/><path d="M25 39L50 19L75 39V68H25ZM45 68V50H58V68"/>' : '<path d="M5 64Q32 27 51 47T95 22M5 78Q32 41 51 61T95 36M5 50Q32 13 51 33T95 8"/>'}</svg>`;
}

function index(): string {
  return `<main id="main"><section class="index-intro"><p class="eyebrow">FIELD SERVICES / 2027 SEASON</p><h1>Good work. <br><em>On the ground.</em></h1><div class="intro-note"><p>Practical care for the places that matter.<br>People, a robot carrier, and a record of every pass.</p><span class="availability"><i></i> Two services open for reservations</span></div></section>
    <section class="offer-grid" aria-label="Available offers">
      <a class="offer-card restoration-card" data-offer-link href="/offers/restoration"><div class="card-top"><span class="eyebrow">01 / RESTORATION CONTRACTORS</span><span class="arrow" aria-hidden="true">↗</span></div>${icon("leaf")}<div><h2>Keep the <br><em>comeback native.</em></h2><p>Year-2+ invasive follow-up sweeps.<br>Hand-pull. Cut. Measure. Repeat.</p></div><div class="card-bottom"><span>From <b>${money(offerPrices.restoration.light)}</b> / acre-pass</span><span>Explore restoration <span aria-hidden="true">→</span></span></div></a>
      <a class="offer-card zone-card" data-offer-link href="/offers/zone-0"><div class="card-top"><span class="eyebrow">02 / BAY AREA HOMEOWNERS</span><span class="arrow" aria-hidden="true">↗</span></div>${icon("home")}<div><h2>A little space. <br><em>A lot of care.</em></h2><p>The first five feet around your home.<br>Seasonal upkeep. A dated record.</p></div><div class="card-bottom"><span><b>${money(offerPrices.zone0.annual)}</b> / year</span><span>Explore Zone 0 <span aria-hidden="true">→</span></span></div></a>
    </section><p class="index-fine">Test prices for planned 2027 services. Reserve interest now; no payment or deposit.</p>
    <section class="coming-section" aria-labelledby="coming-title"><div class="section-head"><p class="eyebrow">MORE GROUND TO COVER</p><h2 id="coming-title">Next in the field.</h2></div><div class="coming-grid">${["HOA fuel zones", "Utility rights-of-way", "Land-trust monitoring"].map((title, i) => `<article>${icon("line")}<span class="eyebrow">0${i + 3} / COMING 2027</span><h3>${title}</h3><p>In planning. Reservations aren’t open yet.</p></article>`).join("")}</div></section>
    <aside class="index-note"><span class="eyebrow">PEOPLE FIRST. PROOF WITH EVERY PASS.</span><p>Our field crew leads the work, with a teleoperated robot carrier. Robots take on more as they prove out.</p></aside></main>`;
}

const details: Record<
  OfferSlug,
  {
    audience: string;
    title: string;
    intro: string;
    steps: [string, string][];
    faq: [string, string][];
  }
> = {
  restoration: {
    audience: "FOR RESTORATION & HABITAT CONTRACTORS",
    title: "Keep the <br>comeback <em>native.</em>",
    intro:
      "You did the hard reset. We handle the year-2+ invasive follow-up sweeps—and leave a measured record of every pass.",
    steps: [
      [
        "Walk the regrowth.",
        "We agree the treated area, target plants and timing with your team. French broom seedlings, for example.",
      ],
      [
        "Pull. Cut. Return.",
        "Our field crew hand-pulls or cuts the targets, with a teleoperated robot carrier. No herbicide.",
      ],
      [
        "Show the work.",
        "A before/after map, plant counts and photos from each measured scan. Ready for your invoice or report.",
      ],
    ],
    faq: [
      [
        "Who does the work in 2027?",
        "Our field crew, supported by a teleoperated robot carrier. Robots take over more of each pass only as they prove out. We are not offering autonomous field work today.",
      ],
      [
        "Is this an initial clearance service?",
        "This offer is for year-2+ follow-up on already treated invasive sites. Tell us the species, density and access; we’ll confirm whether the site is a fit.",
      ],
      [
        "What counts as an acre-pass?",
        "One sweep of one acre. Density sets the test rate; repeat passes are priced separately. We’ll agree scope and a quote before you commit.",
      ],
      [
        "What does a reservation mean?",
        "It records your interest at these test prices. We’ll contact you about site fit and a possible 2027 slot. It is not a confirmed booking, contract or payment.",
      ],
    ],
  },
  "zone-0": {
    audience: "FOR HOMEOWNERS / BAY AREA FIRST",
    title: "A little space. <br><em>A lot of care.</em>",
    intro:
      "The first five feet around your home, kept ember-ready through the year. Thoughtful upkeep, with a dated scan record after every visit.",
    steps: [
      [
        "Start at the edge.",
        "A setup visit to walk the first five feet, agree the work and clear dry litter and target plants.",
      ],
      [
        "Keep coming back.",
        "Two upkeep visits through the year. We revisit the perimeter and address new buildup within the agreed scope.",
      ],
      [
        "Keep the record.",
        "A dated scan record with photos after each visit, designed to support conversations with an inspector or insurer.",
      ],
    ],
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
        "One setup visit, two upkeep visits and a dated record after each. We confirm property fit and scope before booking. Building repairs, major landscaping and continuous maintenance are not included; check for new litter between visits.",
      ],
      [
        "Where and when will you work?",
        "The planned 2027 service area starts in the Bay Area. The crew leads the work, with a teleoperated robot carrier where suitable. Your reservation helps us plan the route; it does not guarantee a slot.",
      ],
    ],
  },
};

function pricing(slug: OfferSlug): string {
  const p = offerPrices.restoration;
  return `<section class="pricing-section" id="pricing" aria-labelledby="pricing-title"><div class="section-head"><p class="eyebrow">A CLEAR PLACE TO START</p><h2 id="pricing-title">${slug === "restoration" ? "By the acre.<br>By the pass." : "Three visits.<br>One annual plan."}</h2><p>Test pricing for 2027.<br>We’ll confirm fit and scope together.</p></div><div class="price-panel">${slug === "restoration" ? `<div class="price-row"><div><h3>Light</h3><p>Fewer than 1,000 plants / acre</p></div><div><strong>${money(p.light)}</strong><span>/ acre-pass</span></div></div><div class="price-row"><div><h3>Medium</h3><p>1,000–5,000 plants / acre</p></div><div><strong>${money(p.medium)}</strong><span>/ acre-pass</span></div></div><div class="price-row"><div><h3>Heavy</h3><p>More than 5,000 plants / acre</p></div><strong class="quote">Quoted</strong></div><div class="pilot"><span class="eyebrow">2027 SEASON PILOT</span><p><b>${p.pilotAcres} acres · about ${money(p.pilot)}</b></p><p>A seasonal pilot scoped with you. Total depends on density and the agreed number of passes.</p></div>` : `<div class="annual-price"><span class="eyebrow">ZONE 0 / ANNUAL CARE</span><p><strong>${money(offerPrices.zone0.annual)}</strong><span> / year</span></p><ul><li>One setup visit</li><li>Two upkeep visits</li><li>Dated scan records</li></ul><p class="small">Bay Area first · planned for 2027</p></div>`}<a class="button" href="#reserve">Reserve a 2027 slot <span aria-hidden="true">↗</span></a><p class="small price-note">No payment. No deposit. No obligation.</p></div></section>`;
}

function field(id: string, label: string, type = "text", extra = "", required = true): string {
  return `<label class="field" for="${id}"><span>${label}${required ? "" : " <small>(optional)</small>"}</span><input id="${id}" data-field="${id}" type="${type}" ${required ? "required" : ""} ${extra}></label>`;
}

function reservation(slug: OfferSlug): string {
  return `<section class="reserve-section" id="reserve" aria-labelledby="reserve-title"><div class="section-head"><p class="eyebrow">LET’S PLAN THE NEXT PASS</p><h2 id="reserve-title">Reserve a<br><em>2027 slot.</em></h2><p>Tell us a little about your ${slug === "restoration" ? "site" : "home"}. We’ll get in touch to confirm fit, timing and scope.</p><p class="small">A reservation records interest.<br>Your booking is confirmed only after we agree the details.</p></div>
    <form id="reservation-form" aria-label="Reserve a 2027 slot"><div class="form-grid">
      ${field("name", "Name", "text", 'autocomplete="name" maxlength="200"')}${field("email", "Email", "email", 'autocomplete="email" maxlength="254"')}
      ${field("organisation", "Organisation", "text", 'autocomplete="organization" maxlength="200"', false)}
      <label class="field" for="role"><span>Your role</span><select id="role" data-field="role" required><option value="">Choose your role</option>${(slug === "restoration" ? ["Restoration contractor", "Habitat contractor", "Land manager", "Other"] : ["Homeowner", "Property manager", "Other"]).map((r) => `<option>${r}</option>`).join("")}</select></label>
      ${field("siteLocation", "Site location (city / county)", "text", 'maxlength="200"')}
      ${slug === "restoration" ? field("approxAcres", "Approximate acres", "number", 'min="0.01" max="1000000" step="any" inputmode="decimal"') : field("homeCity", "Home address — city only", "text", 'autocomplete="address-level2" maxlength="120"')}
      <label class="field wide" for="timing"><span>Preferred timing</span><select id="timing" data-field="timing" required><option value="">Choose a window</option><option>Spring 2027</option><option>Summer 2027</option><option>Fall 2027</option><option>Flexible in 2027</option></select></label>
      <label class="field wide" for="notes"><span>Notes <small>(optional)</small></span><textarea id="notes" data-field="notes" rows="3" maxlength="3000" placeholder="${slug === "restoration" ? "Target species, last treatment, access…" : "Anything we should know about the property…"}"></textarea></label>
    </div><div class="honey" aria-hidden="true"><label for="website">Website</label><input id="website" data-field="website" tabindex="-1" autocomplete="off" maxlength="500"></div>
    <p class="form-privacy small">We store your details to respond to this request, along with the offer and referral code. Page visits record the offer and code too. No payment details are collected. Ask us in your reply to delete your enquiry.</p>
    <button class="button" type="submit" disabled>Reserve a 2027 slot <span aria-hidden="true">↗</span></button><p class="small">No payment or deposit. Test price${slug === "zone-0" ? `: ${money(offerPrices.zone0.annual)} / year` : "s shown above"}.</p>
    <p id="form-status" role="status" aria-live="polite" tabindex="-1"></p><noscript><p>Please enable JavaScript to send a reservation. Nothing has been sent.</p></noscript></form></section>`;
}

function offer(slug: OfferSlug): string {
  const d = details[slug];
  return `<main id="main"><section class="offer-hero"><div class="hero-copy"><a class="back-link" data-offer-link href="/offers">← All field services</a><p class="eyebrow">${d.audience}</p><h1>${d.title}</h1><p class="hero-intro">${d.intro}</p><a class="button" href="#reserve">Reserve a 2027 slot <span aria-hidden="true">↗</span></a><p class="hero-footnote">${slug === "restoration" ? "2027 field season · No herbicide" : `${money(offerPrices.zone0.annual)} / year · Bay Area first`}</p></div>${scene(slug)}</section>
    <div class="promise-strip"><span>01 / ${slug === "restoration" ? "Follow-up, not a fresh start" : "The first five feet"}</span><span>02 / Crew-led care</span><span>03 / A record with every visit</span></div>
    <section class="work-section" aria-labelledby="work-title"><div class="section-head"><p class="eyebrow">THE WORK, MADE SIMPLE</p><h2 id="work-title">${slug === "restoration" ? "Less regrowth.<br>More to show for it." : "Care that comes<br>back around."}</h2></div><div class="steps">${d.steps.map(([title, copy], i) => `<article><span class="step-number">0${i + 1}</span><h3>${title}</h3><p>${copy}</p></article>`).join("")}</div></section>
    ${pricing(slug)}${reservation(slug)}
    <section class="faq-section" aria-labelledby="faq-title"><div class="section-head"><p class="eyebrow">BEFORE YOU RESERVE</p><h2 id="faq-title">A few good<br>questions.</h2></div><div class="faqs">${d.faq.map(([q, a]) => `<details><summary>${q}<span aria-hidden="true">+</span></summary><p>${a}</p></details>`).join("")}</div></section></main>`;
}

/** Rendered by Vite in dev/build and by the offline preview writer; no browser or API needed. */
export function renderPage(page: OfferPage): string {
  return `${header(page)}${page === "offers" ? index() : offer(page)}${footer()}`;
}

export function offerDocument(html: string): string {
  const match = /data-offer-page="(offers|restoration|zone-0)"/.exec(html);
  if (!match) return html;
  const page = match[1] as OfferPage;
  return html
    .replace("<!-- offer-content -->", renderPage(page))
    .replace("<!-- brand-style -->", `<style>:root{${brandStyles}}</style>`)
    .replace(
      "<title>Field services</title>",
      `<title>${escape(titles[page])} | ${escape(brand.name)}</title>`,
    );
}
