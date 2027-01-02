// Real US addresses offered while someone types, from Geoapify (free up to 3,000 questions a day). Its key
// is public: it is set at build time and locked to our own address at Geoapify. The list is only a help.
// Without a key, or an answer, the field is a plain one, and whether the address is in the United States
// is for our API to say (services/addresses.py). Photon's public server refuses pages like ours.
const GEOAPIFY = "https://api.geoapify.com/v1/geocode/autocomplete";
const KEY = import.meta.env.VITE_GEOAPIFY_KEY ?? "";

/** The addresses in an answer of Geoapify's, as people write them, each once. */
export function written(answer, typed) {
  // A street it knows without the house: the number they typed goes in front.
  const typedNumber = /^\s*(\d+[A-Za-z]?(?:-\d+)?)\s/.exec(typed)?.[1];
  const all = (answer.results ?? []).map((p) => {
    const number = p.housenumber ?? (p.result_type === "street" ? typedNumber : "");
    const town = p.city ?? p.county;
    if (p.country_code !== "us" || !p.street || !town || !p.state_code) return "";
    const line = number ? `${number} ${p.street}` : p.street;
    return `${line}, ${town}, ${p.state_code} ${p.postcode ?? ""}`.trim();
  });
  return [...new Set(all.filter(Boolean))].slice(0, 4);
}

/** Makes a text field offer them in the list beside it. */
export function addresses(field, list, { key = KEY, rest = 250 } = {}) {
  if (!key) return;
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
  // Both ask for this, Geoapify with a link.
  const from = Object.assign(document.createElement("li"), {
    role: "presentation",
    className: "from",
    innerHTML: `<a href="https://www.geoapify.com/" target="_blank" rel="noopener" tabindex="-1">Powered by Geoapify</a> © OpenStreetMap`,
  });
  const show = (found) => {
    list.replaceChildren(
      ...found.map((text, i) =>
        Object.assign(document.createElement("li"), {
          id: `found-${i}`,
          role: "option",
          textContent: text,
        }),
      ),
      from,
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
    const query = new URLSearchParams({
      text: typed,
      filter: "countrycode:us",
      lang: "en",
      limit: 8,
      format: "json",
      apiKey: key,
    });
    try {
      const r = await fetch(`${GEOAPIFY}?${query}`, { signal });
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
