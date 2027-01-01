// Real US addresses offered while someone types. They come from OpenStreetMap through Photon, which
// needs no key and answers the browser itself. It is only a help: whether the address is in the
// United States is for our API to say (services/addresses.py), and without Photon the field is a plain one.
const PHOTON = "https://photon.komoot.io/api/";
const STATES =
  "Alabama AL,Alaska AK,Arizona AZ,Arkansas AR,California CA,Colorado CO,Connecticut CT,Delaware DE,District of Columbia DC,Florida FL,Georgia GA,Hawaii HI,Idaho ID,Illinois IL,Indiana IN,Iowa IA,Kansas KS,Kentucky KY,Louisiana LA,Maine ME,Maryland MD,Massachusetts MA,Michigan MI,Minnesota MN,Mississippi MS,Missouri MO,Montana MT,Nebraska NE,Nevada NV,New Hampshire NH,New Jersey NJ,New Mexico NM,New York NY,North Carolina NC,North Dakota ND,Ohio OH,Oklahoma OK,Oregon OR,Pennsylvania PA,Puerto Rico PR,Rhode Island RI,South Carolina SC,South Dakota SD,Tennessee TN,Texas TX,Utah UT,Vermont VT,Virginia VA,Washington WA,West Virginia WV,Wisconsin WI,Wyoming WY";
const SHORT = new Map(STATES.split(",").map((s) => [s.slice(0, -3), s.slice(-2)]));

/** The addresses in an answer of Photon's, as people write them, each once. */
export function written(answer, typed) {
  // A street it knows without the house: the number they typed goes in front.
  const typedNumber = /^\s*(\d+[A-Za-z]?(?:-\d+)?)\s/.exec(typed)?.[1];
  const all = (answer.features ?? []).map(({ properties: p }) => {
    const street = p.street ?? (p.type === "street" ? p.name : "");
    const number = p.housenumber ?? (p.type === "street" ? typedNumber : "");
    const town = p.city ?? p.town ?? p.village ?? p.county;
    const state = SHORT.get(p.state);
    if (p.countrycode !== "US" || !street || !town || !state) return "";
    const line = number ? `${number} ${street}` : street;
    return `${line}, ${town}, ${state} ${p.postcode ?? ""}`.trim();
  });
  return [...new Set(all.filter(Boolean))].slice(0, 4);
}

/** Makes a text field offer them in the list beside it. */
export function addresses(field, list, { rest = 250 } = {}) {
  let wait = 0;
  let asked = null;
  let at = -1;
  const options = () => [...list.querySelectorAll("[role=option]")];
  const point = (n) => {
    at = n;
    options().forEach((o, i) => o.setAttribute("aria-selected", i === n));
    if (n < 0) field.removeAttribute("aria-activedescendant");
    else field.setAttribute("aria-activedescendant", options()[n].id);
  };
  const shut = () => {
    clearTimeout(wait);
    asked?.abort();
    list.hidden = true;
    field.setAttribute("aria-expanded", "false");
    point(-1);
  };
  const take = (option) => {
    field.value = option.textContent;
    shut();
  };
  const show = (found) => {
    list.replaceChildren(
      ...found.map((text, i) =>
        Object.assign(document.createElement("li"), {
          id: `found-${i}`,
          role: "option",
          textContent: text,
        }),
      ),
      // Its licence asks for this.
      Object.assign(document.createElement("li"), {
        role: "presentation",
        className: "from",
        textContent: "© OpenStreetMap",
      }),
    );
    list.hidden = !found.length;
    field.setAttribute("aria-expanded", `${!!found.length}`);
    point(-1);
    // On a phone the keyboard covers half the page, and the list with it.
    const { offsetTop, height } = visualViewport;
    if (found.length && list.getBoundingClientRect().bottom > offsetTop + height)
      list.parentElement.scrollIntoView({ block: "start" });
  };
  const ask = async () => {
    const typed = field.value.trim();
    asked = new AbortController();
    const { signal } = asked;
    const query = new URLSearchParams({ q: typed, limit: 10, lang: "en", countrycode: "US" });
    query.append("layer", "house");
    query.append("layer", "street");
    try {
      const r = await fetch(`${PHOTON}?${query}`, { signal, referrerPolicy: "origin" });
      if (!r.ok) throw new Error(`addresses: ${r.status}`);
      const answer = await r.json();
      if (!signal.aborted) show(written(answer, typed));
    } catch (e) {
      if (signal.aborted) return;
      console.warn(e);
      show([]);
    }
  };
  field.addEventListener("input", () => {
    clearTimeout(wait);
    asked?.abort();
    if (field.value.trim().length < 5) shut();
    else wait = setTimeout(ask, rest);
  });
  field.addEventListener("keydown", (e) => {
    const all = options();
    if (list.hidden || !all.length) return;
    if (e.key === "ArrowDown") point((at + 1) % all.length);
    else if (e.key === "ArrowUp") point((at < 1 ? all.length : at) - 1);
    else if (e.key === "Enter" && at >= 0) take(all[at]);
    else if (e.key === "Escape") shut();
    else return;
    e.preventDefault();
  });
  // Before the field loses focus, so the list is still there to be tapped.
  list.addEventListener("pointerdown", (e) => e.preventDefault());
  list.addEventListener("click", (e) => {
    const option = e.target.closest("[role=option]");
    if (option) take(option);
  });
  field.addEventListener("blur", shut);
}
