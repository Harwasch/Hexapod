import type { components } from "@twin/contracts";
import { useEffect, useState } from "react";
import { Mail, QrCode, RotateCw, Smartphone } from "lucide-react";
import { useSettings } from "@/state/settings";
import { ageNeeded, confirmAge, customerSignIn, sendCode, verifyCode } from "./account";
import { browserPairing, clock, left, qrImage, type Challenge } from "./pairing";

function remember(token: unknown, retry: () => void) {
  if (typeof token !== "string" || !token.trim()) return false;
  useSettings.getState().set({ writeToken: token.trim() });
  retry();
  return true;
}

function BrowserCode({ retry }: { retry: () => void }) {
  const [value, setValue] = useState<Challenge>();
  const [failed, setFailed] = useState(false);
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let countdown: number | undefined;
    async function start() {
      const challenge = (await (await browserPairing(signal)).json()) as Challenge;
      if (signal.aborted) return;
      if (!challenge.code || !challenge.pollToken || !challenge.qrSvg || !left(challenge))
        throw Error();
      setValue(challenge);
      setSeconds(left(challenge));
      countdown = window.setInterval(() => {
        const remaining = left(challenge);
        setSeconds(remaining);
        if (!remaining) {
          window.clearInterval(countdown);
          controller.abort();
          window.clearTimeout(timer);
          setFailed(true);
        }
      }, 1000);
      async function poll() {
        const response = await browserPairing(signal, challenge.pollToken);
        if (signal.aborted) return;
        if (response.status === 202) return schedule();
        if (response.status !== 200 || !left(challenge)) throw Error();
        const result = (await response.json()) as components["schemas"]["BrowserToken"];
        if (!signal.aborted && !remember(result.token, retry)) throw Error();
      }
      function schedule() {
        timer = window.setTimeout(() => void poll().catch(fail), 1500);
      }
      schedule();
    }
    function fail() {
      window.clearInterval(countdown);
      if (!signal.aborted) setFailed(true);
    }
    void start().catch(fail);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.clearInterval(countdown);
    };
  }, [retry]);
  if (failed)
    return (
      <button className="retry-code" onClick={retry}>
        <RotateCw />
        Retry
      </button>
    );
  if (!value) return <QrCode aria-label="Connecting" />;
  return (
    <>
      <img className="pair-qr" src={qrImage(value.qrSvg)} alt="Sign in with iPhone" />
      <div className="pair-meta">
        <Smartphone />
        <code>{value.code}</code>
        <time>{clock(seconds)}</time>
      </div>
    </>
  );
}

function field(form: FormData, name: string): string {
  const value = form.get(name);
  return typeof value === "string" ? value.trim() : "";
}

function EmailCode({ retry }: { retry: () => void }) {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [age, setAge] = useState(ageNeeded);
  async function answer(yes: boolean) {
    setBusy(true);
    try {
      await confirmAge(yes);
      if (yes) retry();
      else {
        setAge(0);
        setSent(false);
      }
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  if (age)
    return (
      <div className="sign-age">
        <button disabled={busy} onClick={() => void answer(true)}>
          I&apos;m {age} or older
        </button>
        <button className="sign-method" disabled={busy} onClick={() => void answer(false)}>
          I&apos;m under {age}
        </button>
      </div>
    );
  async function submit(form: FormData) {
    setBusy(true);
    setFailed(false);
    try {
      if (!sent) {
        const value = field(form, "email");
        await sendCode(value);
        setEmail(value);
        setSent(true);
      } else {
        await verifyCode(email, field(form, "code"));
        if (ageNeeded()) setAge(ageNeeded());
        else retry();
      }
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void submit(new FormData(event.currentTarget));
      }}
    >
      {sent ? (
        <input
          key="code"
          aria-label="Code"
          name="code"
          inputMode="numeric"
          autoComplete="one-time-code"
          aria-invalid={failed}
          required
        />
      ) : (
        <input
          key="email"
          aria-label="Email"
          name="email"
          type="email"
          autoComplete="email"
          aria-invalid={failed}
          required
        />
      )}
      <button disabled={busy}>{sent ? "Sign in" : <Mail aria-label="Send code" />}</button>
    </form>
  );
}

type Method = "email" | "phone" | "token";

export function SignIn({ retry }: { retry: () => void }) {
  const [method, setMethod] = useState<Method>(() =>
    new URLSearchParams(location.search).has("token")
      ? "token"
      : customerSignIn
        ? "email"
        : "phone",
  );
  const manual = method === "token";
  const others = (["email", "phone", "token"] as const).filter(
    (m) => m !== method && (m !== "email" || customerSignIn),
  );
  const labels: Record<Method, string> = {
    email: "Use email",
    phone: "Use phone",
    token: "Use token",
  };
  return (
    <section className="scene-prompt sign-in">
      <h1>Sign in</h1>
      {method === "email" ? (
        <EmailCode retry={retry} />
      ) : manual ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            remember(new FormData(event.currentTarget).get("token"), retry);
          }}
        >
          <input
            aria-label="Write token"
            type="password"
            name="token"
            autoComplete="off"
            required
          />
          <button>Connect</button>
        </form>
      ) : (
        <BrowserCode retry={retry} />
      )}
      {others.map((m) => (
        <button key={m} className="sign-method" onClick={() => setMethod(m)}>
          {labels[m]}
        </button>
      ))}
    </section>
  );
}
