import { useEffect, useEffectEvent, useRef, useState } from "react";
import { accountEmail, sendCode } from "../scene/account";
import { Refused } from "./api";

function message(error: unknown) {
  if (error instanceof Refused) {
    if (error.status === 422) return "Wrong code";
    if (error.code === "too_many_attempts") return "Too many attempts";
    if (error.code === "verify_email") return "Verify your email address first";
    if (error.code === "account_changed") return "Account changed";
  }
  return (error as { status?: number } | null)?.status === 429
    ? "Limit reached"
    : "Service unavailable";
}

export function EmailVerification({
  verify,
  done,
  back,
}: {
  verify: (otp: string) => Promise<void>;
  done: () => void;
  back: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [code, setCode] = useState("");
  const started = useRef(false);
  const active = useRef(false);
  const email = accountEmail();
  async function send() {
    if (!email || busy) return;
    setBusy(true);
    setError("");
    setCode("");
    try {
      await sendCode(email);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }
  const begin = useEffectEvent(send);
  useEffect(() => {
    active.current = true;
    if (!started.current) {
      started.current = true;
      void begin();
    }
    return () => {
      active.current = false;
    };
  }, []);
  async function submit() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await verify(code);
      if (active.current) done();
    } catch (reason) {
      setError(message(reason));
      setCode("");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h2 id="tv-question" tabIndex={-1}>
        Sign in again
      </h2>
      {email ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <label>
            Code
            <input
              required
              autoComplete="one-time-code"
              inputMode="numeric"
              pattern="[0-9]{6}"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <div className="tv-actions">
            <button type="button" onClick={back}>
              Back
            </button>
            <button type="button" disabled={busy} onClick={() => void send()}>
              Resend
            </button>
            <button disabled={busy}>Verify</button>
          </div>
        </form>
      ) : (
        <>
          <p role="alert">Verify your email address first</p>
          <button onClick={back}>Back</button>
        </>
      )}
    </>
  );
}
