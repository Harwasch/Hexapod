import { useState } from "react";
import { companyProviders, connection, security, socialProvider } from "./hosted";

function useProof() {
  const [busy, wait] = useState(false);
  const [failed, fail] = useState(false);
  function run(proof: () => Promise<void>) {
    if (busy) return;
    wait(true);
    fail(false);
    void proof()
      .catch(() => fail(true))
      .finally(() => wait(false));
  }
  return { busy, run, error: failed && <p role="alert">Sign-in failed</p> };
}

export function Methods({
  done,
  before,
  reauthenticate,
}: {
  done: () => void;
  before: (() => Promise<void>) | undefined;
  reauthenticate: boolean;
}) {
  const { busy, run, error } = useProof();
  return (
    <>
      <button
        disabled={busy}
        onClick={() =>
          run(async () => {
            await connection().passkey();
            done();
          })
        }
      >
        Use passkey
      </button>
      {!reauthenticate && socialProvider("apple") && (
        <button
          disabled={busy}
          onClick={() =>
            run(async () => {
              await before?.();
              await connection().social("apple");
            })
          }
        >
          Continue with Apple
        </button>
      )}
      {!reauthenticate &&
        companyProviders().map((p) => (
          <button
            key={p.id}
            disabled={busy}
            onClick={() =>
              run(async () => {
                await before?.();
                await connection().company(p.id, p.origin);
              })
            }
          >
            {p.name}
          </button>
        ))}
      {error}
    </>
  );
}

export function SecondStep({ done, back }: { done: () => void; back: () => void }) {
  const { busy, run, error } = useProof();
  const [backup, setBackup] = useState(false);
  const label = backup ? "Backup code" : "App code";
  return (
    <section className="scene-prompt sign-in">
      <h1>Two-step sign-in</h1>
      <form
        key={label}
        onSubmit={(event) => {
          event.preventDefault();
          const value = new FormData(event.currentTarget).get("code");
          if (typeof value !== "string") return;
          const code = value.trim();
          run(async () => {
            await security.verify(code, backup);
            done();
          });
        }}
      >
        <input
          aria-label={label}
          placeholder={label}
          name="code"
          inputMode={backup ? "text" : "numeric"}
          autoComplete="one-time-code"
          required
        />
        {error}
        <button disabled={busy}>Verify</button>
      </form>
      <button disabled={busy} onClick={() => setBackup(!backup)}>
        {backup ? "App code" : "Backup code"}
      </button>
      <button disabled={busy} onClick={back}>
        Back
      </button>
    </section>
  );
}
