// Reserving a drone scan: a refundable deposit by Apple Pay, Google Pay or card, all through Stripe.
// While no Stripe account is connected the page shows a preview: its buttons open no payment sheet,
// it has no field to type a card number into, and nothing is sent.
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

/** `film(n)`: 0 while it is being decided, 2 once it is paid. Returns what opens the page anew. */
export function checkout(film) {
  let pay = null; // how the card form pays
  let opened = null;
  const say = (text) => {
    $("trouble").textContent = text;
  };
  const busy = (on) => {
    $("next").disabled = on;
  };
  const face = (n) => {
    film(n === 2 ? 2 : 0);
    $("checkout").hidden = n === 2;
    $("paid").hidden = n !== 2;
    $("card").hidden = n !== 1;
    $("by-card").hidden = n === 1;
    $("order").classList.toggle("filling", n === 1);
    say("");
    busy(false);
  };
  const paid = () => {
    face(2);
    $("order").reset();
    scrollTo({ top: 0, behavior: "instant" });
    $("paid").firstElementChild.focus({ preventScroll: true });
  };

  const price = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: DEPOSIT.currency,
    minimumFractionDigits: DEPOSIT.amount % 100 ? 2 : 0,
  }).format(DEPOSIT.amount / 100);
  $("cost").textContent = price;
  $("next").textContent = `Pay ${price}`;
  $("by-card").onclick = () => {
    face(1);
    $("o-mail").focus({ preventScroll: true });
  };
  $("order").onsubmit = (e) => {
    e.preventDefault();
    if (pay && !$("card").hidden && !$("next").disabled) void pay();
  };

  const preview = () => {
    const apple = CSS.supports("-webkit-appearance", "-apple-pay-button");
    $("apple").hidden = !apple;
    $("google").hidden = apple;
    $("apple").onclick = $("google").onclick = pay = paid;
    $("o-card").hidden = false;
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
          paid();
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
    pay = () => settle(typed, $("o-mail").value.trim());
  };

  const ready = async () => {
    const r = await fetch("/deposit");
    const { key } = r.headers.get("Content-Type")?.includes("json") ? await r.json() : {};
    $("trial").hidden = !!key && !key.startsWith("pk_test");
    $("trial-paid").hidden = $("trial").hidden;
    if (key) await connect(key);
    else preview();
    $("by-card").disabled = false;
  };
  return () => {
    face(0);
    // Back from a bank's own page, which Stripe opens for the few cards that need one.
    if (new URLSearchParams(location.search).get("redirect_status") === "succeeded") {
      history.replaceState(null, "", `/${location.hash}`);
      paid();
    }
    opened ??= ready().catch((e) => {
      console.warn(e);
      opened = null;
      say("Payment didn't load. Please try again.");
    });
  };
}
