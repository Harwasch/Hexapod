// Reserving a drone scan: a refundable deposit by Apple Pay, Google Pay or card, all through Stripe.
// First a few questions, sent to us through functions/request.js. While no Stripe account is connected
// the pay buttons only end on a page that says the deposit is still to come.
import { renderSVG } from "uqr";
import { DEPOSIT } from "../functions/price.js";

const $ = (id) => document.getElementById(id);
const looks = {
  theme: "night",
  variables: {
    colorPrimary: "#f5f4f0",
    colorBackground: "#1b1f1e",
    colorText: "#f5f4f0",
    colorDanger: "#ff8a80",
    borderRadius: "14px",
    fontFamily: '"Instrument Sans", system-ui, sans-serif',
    fontSizeBase: "17px",
  },
};

// What we ask, by where the scan is.
const ACRES = ["Under 1 acre", "1–10 acres", "Over 10 acres"];
export const ASK = {
  Outside: { kind: ["Yard", "Farm", "Building site", "Open land", "Other"], size: ACRES },
  Inside: {
    kind: ["Home", "Office", "Shop", "Warehouse", "Other"],
    size: ["Under 2,000 sq ft", "2,000–10,000 sq ft", "Over 10,000 sq ft"],
  },
  Both: { kind: ["Home", "Business", "Farm", "Building site", "Other"], size: ACRES },
};

/** `film(n)`: 0 while it is being decided, 2 once it is sent. Returns what opens the page anew. */
export function checkout(film) {
  let pay = null; // how the card form pays
  let opened = null;
  let sent = ""; // the request that last went off, so going back and on doesn't send it twice
  let link = ""; // where their phone sends a video of the space, once we have the request
  let watch = 0;
  const form = $("order");
  const say = (text) => {
    $("trouble").textContent = text;
  };
  const busy = (on) => {
    $("next").disabled = $("send").disabled = on;
  };
  // 0 the questions, 1 how to pay, 2 done
  const face = (n) => {
    film(n === 2 ? 2 : 0);
    $("checkout").hidden = n === 2;
    $("paid").hidden = n !== 2;
    $("ask").hidden = n !== 0;
    $("pay").hidden = n !== 1;
    card(false);
    form.classList.toggle("asking", n === 0);
    say("");
    busy(false);
  };
  const card = (on) => {
    $("card").hidden = !on;
    $("by-card").hidden = on;
    form.classList.toggle("filling", on);
  };
  const done = (paid) => {
    face(2);
    $("done").textContent = paid ? "Your spot is reserved" : "Request sent";
    $("unpaid").hidden = paid;
    invite();
    form.reset();
    offer();
    sent = "";
    scrollTo({ top: 0, behavior: "instant" });
    $("done").focus({ preventScroll: true });
  };

  // Asked for only now, so it can never stand between someone and their spot.
  const phone = matchMedia("(pointer: coarse) and (hover: none)");
  const invite = () => {
    clearTimeout(watch);
    $("show-us").hidden = !link;
    $("got-film").hidden = true;
    $("leave").classList.toggle("quiet", !!link);
    $("leave").textContent = link ? "Skip" : "Done";
    if (!link) return;
    $("to-phone").hidden = phone.matches;
    $("film-here").hidden = !phone.matches;
    $("film-here").href = link;
    $("film-link").firstElementChild.textContent = link.replace(/^https?:\/\//, "");
    $("film-link").lastElementChild.textContent = "Copy";
    $("film-code").innerHTML = renderSVG(link, { border: 0 });
    look(link.split("#")[1], 0);
  };
  $("film-link").onclick = async () => {
    try {
      await navigator.clipboard.writeText(link);
      $("film-link").lastElementChild.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren($("film-link").firstElementChild);
    }
  };
  // The computer says so when the phone's video is in. Asks less and less often, for half an hour.
  const look = (token, n) => {
    watch = setTimeout(
      async () => {
        if (link.split("#")[1] !== token || $("paid").hidden) return;
        const r = document.hidden
          ? null
          : await fetch("/video-link", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ token, step: "status" }),
            }).catch(() => null);
        if (r?.ok && (await r.json().catch(() => ({}))).received) {
          $("show-us").hidden = true;
          $("got-film").hidden = false;
          $("leave").classList.remove("quiet");
          $("leave").textContent = "Done";
        } else if (n < 120) look(token, n + 1);
      },
      n < 40 ? 5000 : 20000,
    );
  };

  const choose = (name, all) => {
    const box = $(`q-${name}`);
    const was = form.elements[name]?.value;
    box.querySelectorAll("label").forEach((l) => l.remove());
    all.forEach((text, i) => {
      const label = document.createElement("label");
      const radio = Object.assign(document.createElement("input"), {
        type: "radio",
        name,
        value: text,
        required: true,
        defaultChecked: name === "where" && i === 0,
      });
      if (text === was) radio.checked = true;
      label.append(radio, text);
      box.append(label);
    });
  };
  const offer = () => {
    const { kind, size } = ASK[form.elements.where.value];
    choose("kind", kind);
    choose("size", size);
  };
  choose("where", Object.keys(ASK));
  offer();
  $("q-where").onchange = offer;

  const price = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: DEPOSIT.currency,
    minimumFractionDigits: DEPOSIT.amount % 100 ? 2 : 0,
  }).format(DEPOSIT.amount / 100);
  $("cost").textContent = price;
  $("next").textContent = `Pay ${price}`;
  $("unpaid").textContent = `Nothing was charged. We’ll email you to take the ${price} deposit.`;
  $("by-card").onclick = () => card(true);
  $("edit").onclick = () => face(0);

  const request = async () => {
    const all = Object.fromEntries(new FormData(form));
    const body = JSON.stringify(all);
    busy(true);
    say("");
    try {
      if (body !== sent) {
        const r = await fetch("/request", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body,
        });
        if (r.status === 400) return say("Please check your email address.");
        if (!r.ok) throw new Error(`request: ${r.status}`);
        sent = body;
        const { video } = await r.json().catch(() => ({}));
        link = video ? `${location.origin}/video#${video}` : "";
      }
      face(1);
      $("edit").firstElementChild.textContent = `${all.kind} · ${all.size}`;
      scrollTo({ top: 0, behavior: "instant" });
    } catch (e) {
      console.warn(e);
      say("That didn’t go through. Please try again.");
    } finally {
      busy(false);
    }
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    if ($("send").disabled || $("next").disabled) return;
    if (!$("ask").hidden) void request();
    else if (pay && !$("card").hidden) void pay();
  };

  // No account to pay into yet: the buttons are there, but none opens a payment sheet or asks for a
  // card, and the last page says that nothing was charged.
  const unconnected = () => {
    const apple = CSS.supports("-webkit-appearance", "-apple-pay-button");
    $("apple").hidden = !apple;
    $("google").hidden = apple;
    $("apple").onclick = $("google").onclick = $("by-card").onclick = () => done(false);
  };

  const connect = async (key) => {
    await new Promise((ok, no) => {
      const s = document.createElement("script");
      // Stripe asks for its script to come from its own address, never from a copy.
      s.src = "https://js.stripe.com/endive/stripe.js";
      s.onload = ok;
      s.onerror = () => no(new Error("Stripe did not load"));
      document.head.append(s);
    });
    const stripe = window.Stripe(key);
    const group = () =>
      stripe.elements({
        mode: "payment",
        ...DEPOSIT,
        paymentMethodTypes: ["card"],
        appearance: looks,
      });
    const orders = new Map(); // one payment per address, so a second try can't charge twice
    const order = async (email) => {
      if (!orders.has(email)) {
        const r = await fetch("/deposit", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email }),
        });
        if (!r.ok) throw new Error(`deposit: ${r.status}`);
        orders.set(email, (await r.json()).secret);
      }
      return orders.get(email);
    };
    const settle = async (elements, email) => {
      busy(true);
      say("");
      try {
        const { error: wrong } = await elements.submit();
        if (wrong) return say(wrong.message);
        const { error } = await stripe.confirmPayment({
          elements,
          clientSecret: await order(email),
          confirmParams: {
            return_url: `${location.origin}/#drone-scan`,
            payment_method_data: { billing_details: { email } },
          },
          redirect: "if_required",
        });
        if (error) say(error.message);
        else {
          orders.clear();
          done(true);
        }
      } catch (e) {
        console.warn(e);
        say("That didn't go through. Please try again.");
      } finally {
        busy(false);
      }
    };

    const quick = group();
    const wallets = quick.create("expressCheckout", {
      emailRequired: true,
      buttonHeight: 55,
      buttonTheme: { applePay: "white", googlePay: "white" },
      paymentMethods: { link: "never" },
    });
    wallets.on("confirm", (e) => settle(quick, e.billingDetails.email));
    wallets.mount("#wallets");

    const typed = group();
    typed
      .create("payment", {
        wallets: { applePay: "never", googlePay: "never" },
        fields: { billingDetails: { email: "never" } },
      })
      .mount("#stripe-card");
    pay = () => settle(typed, form.elements.email.value.trim());
  };

  const ready = async () => {
    const r = await fetch("/deposit");
    const { key } = r.headers.get("Content-Type")?.includes("json") ? await r.json() : {};
    // A test key takes no money, so it is only for us, at /?test#drone-scan. Everyone else is
    // never told a spot was paid for.
    const real =
      !!key && (!key.startsWith("pk_test") || new URLSearchParams(location.search).has("test"));
    if (real) await connect(key);
    else unconnected();
    busy(false);
  };
  return () => {
    face(0);
    busy(!opened);
    // Back from a bank's own page, which Stripe opens for the few cards that need one.
    if (new URLSearchParams(location.search).get("redirect_status") === "succeeded") {
      history.replaceState(null, "", `/${location.hash}`);
      done(true);
    }
    opened ??= ready().catch((e) => {
      console.warn(e);
      opened = null;
      say("This page didn’t load. Please reload it.");
    });
  };
}
