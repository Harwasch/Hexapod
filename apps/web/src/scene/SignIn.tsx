import type { components } from "@twin/contracts";
import { useEffect, useState } from "react";
import { Mail, QrCode, RotateCw, Smartphone } from "lucide-react";
import { useSettings } from "@/state/settings";
import {
  AuthError,
  ageNeeded,
  answerLink,
  confirmAge,
  customerSignIn,
  linkOffered,
  requestReset,
  resetPassword,
  sendCode,
  sendVerification,
  signInGoogle,
  signInPassword,
  signUpPassword,
  verifyCode,
  verifyEmail,
} from "./account";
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

type Submit = (form: FormData) => Promise<void>;

/** One form, its busy and failed states, for every step of every method below. */
function Step({
  submit,
  children,
  button,
}: {
  submit: Submit;
  children: React.ReactNode;
  button: React.ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  return (
    <form
      className={failed ? "failed" : undefined}
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setBusy(true);
        setFailed(false);
        void submit(form)
          .catch(() => setFailed(true))
          .finally(() => setBusy(false));
      }}
    >
      {children}
      <button disabled={busy}>{button}</button>
    </form>
  );
}

const emailInput = (
  <input key="email" aria-label="Email" name="email" type="email" autoComplete="email" required />
);
const codeInput = (
  <input
    key="code"
    aria-label="Code"
    name="code"
    inputMode="numeric"
    autoComplete="one-time-code"
    required
  />
);
function passwordInput(fresh: boolean) {
  return (
    <input
      key={fresh ? "new-password" : "password"}
      aria-label={fresh ? "New password" : "Password"}
      name="password"
      type="password"
      autoComplete={fresh ? "new-password" : "current-password"}
      minLength={8}
      required
    />
  );
}

function EmailCode({ done }: { done: () => void }) {
  const [email, setEmail] = useState("");
  if (!email)
    return (
      <Step
        button={<Mail aria-label="Send code" />}
        submit={async (form) => {
          const value = field(form, "email");
          await sendCode(value);
          setEmail(value);
        }}
      >
        {emailInput}
      </Step>
    );
  return (
    <Step
      button="Sign in"
      submit={async (form) => {
        await verifyCode(email, field(form, "code"));
        done();
      }}
    >
      {codeInput}
    </Step>
  );
}

type PasswordStep = "in" | "up" | "verify" | "reset" | "new";

function Password({ done }: { done: () => void }) {
  const [step, setStep] = useState<PasswordStep>("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  async function verify(address: string, secret: string) {
    await sendVerification(address);
    setEmail(address);
    setPassword(secret);
    setStep("verify");
  }
  const forms: Record<PasswordStep, React.ReactNode> = {
    in: (
      <Step
        button="Sign in"
        submit={async (form) => {
          const address = field(form, "email");
          const secret = field(form, "password");
          try {
            await signInPassword(address, secret);
            done();
          } catch (reason) {
            if (reason instanceof AuthError && reason.code === "EMAIL_NOT_VERIFIED")
              return verify(address, secret);
            throw reason;
          }
        }}
      >
        {emailInput}
        {passwordInput(false)}
      </Step>
    ),
    up: (
      <Step
        button="Create account"
        submit={async (form) => {
          const address = field(form, "email");
          const secret = field(form, "password");
          await signUpPassword(address, secret);
          await verify(address, secret);
        }}
      >
        {emailInput}
        {passwordInput(true)}
      </Step>
    ),
    verify: (
      <Step
        button="Verify"
        submit={async (form) => {
          await verifyEmail(email, field(form, "code"), password);
          done();
        }}
      >
        {codeInput}
      </Step>
    ),
    reset: (
      <Step
        button={<Mail aria-label="Send code" />}
        submit={async (form) => {
          const address = field(form, "email");
          await requestReset(address);
          setEmail(address);
          setStep("new");
        }}
      >
        {emailInput}
      </Step>
    ),
    new: (
      <Step
        button="Set password"
        submit={async (form) => {
          await resetPassword(email, field(form, "code"), field(form, "password"));
          done();
        }}
      >
        {codeInput}
        {passwordInput(true)}
      </Step>
    ),
  };
  const links: [PasswordStep, string][] =
    step === "in"
      ? [
          ["up", "Create account"],
          ["reset", "Forgot password"],
        ]
      : [["in", "Back"]];
  return (
    <>
      {forms[step]}
      {links.map(([to, label]) => (
        <button key={to} className="sign-method" onClick={() => setStep(to)}>
          {label}
        </button>
      ))}
    </>
  );
}

function AgeCheck({ age, answered }: { age: number; answered: (yes: boolean) => void }) {
  const [busy, setBusy] = useState(false);
  function answer(yes: boolean) {
    setBusy(true);
    void confirmAge(yes)
      .then(() => answered(yes))
      .finally(() => setBusy(false));
  }
  return (
    <div className="sign-age">
      <button disabled={busy} onClick={() => answer(true)}>
        I&apos;m {age} or older
      </button>
      <button className="sign-method" disabled={busy} onClick={() => answer(false)}>
        I&apos;m under {age}
      </button>
    </div>
  );
}

/** This browser already opens the founder's places with a saved key: one tap ties them to
 * the sign-in, so they open everywhere without it. */
function LinkPlaces({ answered }: { answered: () => void }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  function answer(yes: boolean) {
    setBusy(true);
    setFailed(false);
    void answerLink(yes)
      .then(answered, () => setFailed(true))
      .finally(() => setBusy(false));
  }
  return (
    <div className="sign-age">
      <button
        className={failed ? "failed" : undefined}
        disabled={busy}
        onClick={() => answer(true)}
      >
        Use for my existing places
      </button>
      <button className="sign-method" disabled={busy} onClick={() => answer(false)}>
        Keep separate
      </button>
    </div>
  );
}

type Method = "email" | "password" | "phone" | "token";

export function SignIn({ retry, ownerOnly = false }: { retry: () => void; ownerOnly?: boolean }) {
  const [method, setMethod] = useState<Method>(() =>
    new URLSearchParams(location.search).has("token")
      ? "token"
      : customerSignIn
        ? "email"
        : ownerOnly
          ? "token"
          : "phone",
  );
  const [age, setAge] = useState(ageNeeded);
  const [link, setLink] = useState(linkOffered);
  const done = () => {
    const owed = ageNeeded();
    const offered = linkOffered();
    setLink(offered);
    setAge(owed);
    if (!owed && !offered) retry();
  };
  const customer = (m: Method) => m === "email" || m === "password";
  const others = (["email", "password", "phone", "token"] as const).filter(
    (m) => m !== method && (!ownerOnly || m !== "phone") && (customerSignIn || !customer(m)),
  );
  const labels: Record<Method, string> = {
    email: "Use email code",
    password: "Use password",
    phone: "Use phone",
    token: "Use token",
  };
  if (link)
    return (
      <section className="scene-prompt sign-in">
        <LinkPlaces answered={done} />
      </section>
    );
  if (age)
    return (
      <section className="scene-prompt sign-in">
        <AgeCheck age={age} answered={(yes) => (yes ? retry() : setAge(0))} />
      </section>
    );
  return (
    <section className="scene-prompt sign-in">
      <h1>Sign in</h1>
      {method === "email" ? (
        <EmailCode done={done} />
      ) : method === "password" ? (
        <Password done={done} />
      ) : method === "token" ? (
        <Step
          button="Connect"
          submit={(form) => {
            remember(form.get("token"), retry);
            return Promise.resolve();
          }}
        >
          <input
            aria-label="Write token"
            type="password"
            name="token"
            autoComplete="off"
            required
          />
        </Step>
      ) : (
        <BrowserCode retry={retry} />
      )}
      {customerSignIn && (
        <button className="sign-google" onClick={() => void signInGoogle()}>
          Continue with Google
        </button>
      )}
      {others.map((m) => (
        <button key={m} className="sign-method" onClick={() => setMethod(m)}>
          {labels[m]}
        </button>
      ))}
    </section>
  );
}
