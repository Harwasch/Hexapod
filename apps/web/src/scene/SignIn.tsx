import type { components } from "@twin/contracts";
import { Fragment, useEffect, useState, type ButtonHTMLAttributes } from "react";
import { LoaderCircle, QrCode, RotateCw, Smartphone } from "lucide-react";
import { hosted, challenging, security, connection, companyProviders } from "../account/hosted";
import { staffLogin } from "@/state/browserAccess";
import { useSettings } from "@/state/settings";
import {
  AuthError,
  accountEmail,
  ageNeeded,
  answerLink,
  confirmAge,
  customerSignIn,
  customerToken,
  linkExisting,
  linkOffered,
  linkPossible,
  requestReset,
  resetPassword,
  sendCode,
  sendVerification,
  signInGoogle,
  signInPassword,
  signOut,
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

const REASONS: Record<string, string> = {
  INVALID_OTP: "Wrong code",
  OTP_EXPIRED: "That code expired. Send a new one.",
  TOO_MANY_ATTEMPTS: "Too many tries. Send a new code.",
  INVALID_EMAIL: "Check the email address",
  INVALID_EMAIL_OR_PASSWORD: "Wrong email or password",
  PASSWORD_TOO_SHORT: "Use a longer password",
  PASSWORD_TOO_LONG: "Use a shorter password",
  USER_ALREADY_EXISTS: "That email has an account. Sign in instead.",
  USER_ALREADY_EXISTS_USE_ANOTHER_EMAIL: "That email has an account. Sign in instead.",
};

/** What to tell the person, whatever failed. Never nothing: a dead button is worse. */
function explain(reason: unknown): string {
  if (!(reason instanceof AuthError) || (!reason.status && !reason.code))
    return "Couldn't connect. Try again.";
  const known = REASONS[reason.code];
  if (known) return known;
  if (reason.status === 429) return "Too many tries. Wait a minute.";
  // Only linking answers this: the key saved here is not (or no longer) the owner's.
  if (reason.status === 403) return "This browser's key doesn't open them. Start empty.";
  if (reason.status === 409) return "This account already has its own places.";
  if (reason.status === 401) return "You were signed out. Sign in again.";
  return "That didn't work. Try again.";
}

/** One action at a time, what it is waiting for, and why the last one failed. */
function useAction() {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  function run(name: string, action: () => Promise<unknown>) {
    setBusy(name);
    setError("");
    void action()
      .catch((reason: unknown) => setError(explain(reason)))
      .finally(() => setBusy(""));
  }
  return { busy, run, alert: error && <p role="alert">{error}</p> };
}

/** The button of the action under way says so; the others only wait. */
function Action({
  busy,
  name,
  ...button
}: { busy: string; name: string } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button type="button" {...button} disabled={!!busy} aria-busy={busy === name}>
      {busy === name && <LoaderCircle className="spin" aria-hidden />}
      {button.children}
    </button>
  );
}

/** One form, its busy and failed states, for every step of every method below. */
function Step({
  submit,
  children,
  button,
}: {
  submit: Submit;
  children: React.ReactNode;
  button: string;
}) {
  const { busy, run, alert } = useAction();
  return (
    <form
      className={alert ? "failed" : undefined}
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        run("submit", () => submit(form));
      }}
    >
      {children}
      {alert}
      <Action type="submit" busy={busy} name="submit">
        {button}
      </Action>
    </form>
  );
}

const emailInput = (
  <input
    key="email"
    aria-label="Email"
    placeholder="Email"
    name="email"
    type="email"
    autoComplete="email"
    autoCapitalize="none"
    required
  />
);
function codeInput(email: string) {
  return (
    <Fragment key="code">
      <p className="sign-email">Code sent to {email}</p>
      <input
        aria-label="Code"
        placeholder="Code"
        name="code"
        className="sign-code"
        inputMode="numeric"
        autoComplete="one-time-code"
        required
      />
    </Fragment>
  );
}
function passwordInput(fresh: boolean) {
  const label = fresh ? "New password" : "Password";
  return (
    <input
      key={label}
      aria-label={label}
      placeholder={label}
      name="password"
      type="password"
      autoComplete={fresh ? "new-password" : "current-password"}
      minLength={fresh ? 8 : undefined}
      required
    />
  );
}

/** Under a code: another one, or another address. */
function CodeLinks({ again, back }: { again: () => Promise<void>; back: () => void }) {
  const { busy, run, alert } = useAction();
  const [sent, setSent] = useState(false);
  return (
    <>
      <div className="sign-links">
        <Action
          className="sign-method"
          busy={busy}
          name="again"
          onClick={() => run("again", () => again().then(() => setSent(true)))}
        >
          {sent ? "Sent again" : "Send again"}
        </Action>
        <button type="button" className="sign-method" onClick={back}>
          Change email
        </button>
      </div>
      {alert}
    </>
  );
}

function EmailCode({ done }: { done: () => void }) {
  const [email, setEmail] = useState("");
  if (!email)
    return (
      <Step
        key="email"
        button="Email me a code"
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
    <>
      <Step
        key="code"
        button="Sign in"
        submit={async (form) => {
          await verifyCode(email, field(form, "code"));
          done();
        }}
      >
        {codeInput(email)}
      </Step>
      <CodeLinks again={() => sendCode(email)} back={() => setEmail("")} />
    </>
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
        key="in"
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
        key="up"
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
        key="verify"
        button="Sign in"
        submit={async (form) => {
          await verifyEmail(email, field(form, "code"), password);
          done();
        }}
      >
        {codeInput(email)}
      </Step>
    ),
    reset: (
      <Step
        key="reset"
        button="Email me a code"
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
        key="new"
        button="Set password"
        submit={async (form) => {
          await resetPassword(email, field(form, "code"), field(form, "password"));
          done();
        }}
      >
        {codeInput(email)}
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
  if (step === "verify" || step === "new")
    return (
      <>
        {forms[step]}
        <CodeLinks
          again={() => (step === "new" ? requestReset(email) : sendVerification(email))}
          back={() => setStep(step === "new" ? "reset" : "in")}
        />
      </>
    );
  return (
    <>
      {forms[step]}
      <div className="sign-links">
        {links.map(([to, label]) => (
          <button key={to} type="button" className="sign-method" onClick={() => setStep(to)}>
            {label}
          </button>
        ))}
      </div>
    </>
  );
}

/** A question a new sign-in must answer: who is asking, the answers, and a way out. */
function Question({
  title,
  answers,
  leave,
}: {
  title: string;
  answers: [label: string, answer: () => Promise<void>][];
  leave: () => void;
}) {
  const { busy, run, alert } = useAction();
  return (
    <section className="scene-prompt sign-in">
      <h1>{title}</h1>
      <p className="sign-email">{accountEmail()}</p>
      {alert}
      {answers.map(([label, answer], index) => (
        <Action
          key={label}
          className={index ? "sign-second" : undefined}
          busy={busy}
          name={label}
          onClick={() => run(label, answer)}
        >
          {label}
        </Action>
      ))}
      <Action
        className="sign-method"
        busy={busy}
        name="leave"
        onClick={() => run("leave", () => signOut().then(leave))}
      >
        Sign out
      </Action>
    </section>
  );
}

/** On an empty list: the way to the places this browser's saved key opens. */
export function ExistingPlaces({ linked }: { linked: () => void }) {
  const { busy, run, alert } = useAction();
  const [offered] = useState(linkPossible);
  if (!offered) return null;
  return (
    <section className="scene-prompt sign-in existing-places">
      <Action
        busy={busy}
        name="link"
        onClick={() => run("link", () => linkExisting().then(linked))}
      >
        Use my existing places
      </Action>
      {alert}
    </section>
  );
}

function Google({ before }: { before?: (() => Promise<void>) | undefined }) {
  const { busy, run, alert } = useAction();
  return (
    <>
      <Action
        className="sign-google"
        busy={busy}
        name="google"
        onClick={() =>
          run("google", async () => {
            await before?.();
            await signInGoogle();
          })
        }
      >
        Continue with Google
      </Action>
      {alert}
      <div className="sign-or">or</div>
    </>
  );
}

type Method = "email" | "password" | "phone" | "token";

export function SignIn({
  retry,
  ownerOnly = false,
  title = "Sign in",
  before,
}: {
  retry: () => void;
  ownerOnly?: boolean;
  /** Set for a visitor saving a scan, who gets the customer methods alone. */
  title?: string;
  /** Finished before the page is left for Google. */
  before?: () => Promise<void>;
}) {
  const hideToken = staffLogin || import.meta.env.VITE_ORGANIZATIONS === "true";
  const [challenge, setChallenge] = useState(false);
  const [backup, setBackup] = useState(false);
  const extra = useAction();
  const [method, setMethod] = useState<Method>(() =>
    !hideToken && new URLSearchParams(location.search).has("token")
      ? "token"
      : customerSignIn
        ? "email"
        : ownerOnly && !hideToken
          ? "token"
          : "phone",
  );
  const [age, setAge] = useState(ageNeeded);
  const [link, setLink] = useState(linkOffered);
  const [tooYoung, setTooYoung] = useState(0);
  /** To the next question, into the app, or back to signing in when the session is gone. */
  const done = () => {
    if (hosted && challenging()) {
      setChallenge(true);
      return;
    }
    setChallenge(false);
    const owed = ageNeeded();
    const offered = linkOffered();
    setLink(offered);
    setAge(owed);
    if (!owed && !offered && customerToken()) retry();
  };
  const customer = (m: Method) => m === "email" || m === "password";
  const others = (["email", "password", "phone", "token"] as const).filter(
    (m) =>
      m !== method &&
      (!hideToken || m !== "token") &&
      (!ownerOnly || m !== "phone") &&
      (!before || customer(m)) &&
      (customerSignIn || !customer(m)),
  );
  const labels: Record<Method, string> = {
    email: "Use email code",
    password: "Use password",
    phone: "Use phone",
    token: hideToken ? "" : "Use token",
  };
  // This browser already opens the founder's places with a saved key: one tap ties them to
  // the sign-in, so they open everywhere without it.
  if (challenge)
    return (
      <section className="scene-prompt sign-in">
        <h1>Two-step sign-in</h1>
        <Step
          key={String(backup)}
          button="Verify"
          submit={async (f) => {
            await security.verify(field(f, "code"), backup);
            done();
          }}
        >
          <input
            aria-label={backup ? "Backup code" : "App code"}
            placeholder={backup ? "Backup code" : "App code"}
            name="code"
            autoComplete="one-time-code"
            required
          />
        </Step>
        <button onClick={() => setBackup(!backup)}>{backup ? "App code" : "Backup code"}</button>
        <button onClick={() => setChallenge(false)}>Back</button>
      </section>
    );
  if (link)
    return (
      <Question
        key="link"
        title="Your existing places"
        answers={[
          ["Use my existing places", () => answerLink(true).then(done)],
          ["Start empty", () => answerLink(false).then(done)],
        ]}
        leave={done}
      />
    );
  if (tooYoung)
    return (
      <section className="scene-prompt sign-in">
        <h1>You need to be {tooYoung} or older</h1>
        <button
          type="button"
          className="sign-second"
          onClick={() => {
            setTooYoung(0);
            done();
          }}
        >
          Back
        </button>
      </section>
    );
  if (age)
    return (
      <Question
        key="age"
        title="How old are you?"
        answers={[
          [`I'm ${age} or older`, () => confirmAge(true).then(done)],
          [`I'm under ${age}`, () => confirmAge(false).then(() => setTooYoung(age))],
        ]}
        leave={done}
      />
    );
  return (
    <section className="scene-prompt sign-in">
      <h1>{title}</h1>
      {customerSignIn && customer(method) && <Google before={before} />}
      {hosted && customer(method) && (
        <>
          <button
            disabled={!!extra.busy}
            onClick={() =>
              extra.run("passkey", async () => {
                await connection().passkey();
                done();
              })
            }
          >
            Use passkey
          </button>
          <button
            disabled={!!extra.busy}
            onClick={() =>
              extra.run("apple", async () => {
                await before?.();
                await connection().social("apple");
              })
            }
          >
            Continue with Apple
          </button>
          {companyProviders().map((p) => (
            <button
              key={p.id}
              disabled={!!extra.busy}
              onClick={() =>
                extra.run("company", async () => {
                  await before?.();
                  await connection().company(p.id, p.origin);
                })
              }
            >
              {p.name}
            </button>
          ))}
          {extra.alert}
        </>
      )}
      {method === "email" ? (
        <EmailCode done={done} />
      ) : method === "password" ? (
        <Password done={done} />
      ) : !hideToken && method === "token" ? (
        <Step
          button="Connect"
          submit={(form) => {
            remember(form.get("token"), retry);
            return Promise.resolve();
          }}
        >
          <input
            aria-label="Write token"
            placeholder="Token"
            type="password"
            name="token"
            autoComplete="off"
            required
          />
        </Step>
      ) : (
        <BrowserCode retry={retry} />
      )}
      <div className="sign-links sign-others">
        {others.map((m) => (
          <button
            key={m}
            type="button"
            className={"sign-method sign-by-" + m}
            onClick={() => setMethod(m)}
          >
            {labels[m]}
          </button>
        ))}
      </div>
    </section>
  );
}
