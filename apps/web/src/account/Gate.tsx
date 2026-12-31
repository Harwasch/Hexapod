import { useState, type ReactNode } from "react";
import { signOut } from "../scene/account";
import { date, field, useAction } from "./actions";
import { Form, Load, Page, State } from "./Controls";
import { enabled, runtime } from "./runtime";
import type { Privacy, Security, Terms } from "./services";

export function Gate({
  signedIn,
  children,
  changed,
  signIn,
}: {
  signedIn: boolean;
  children: ReactNode;
  changed: () => void;
  signIn: () => void;
}) {
  const flags = enabled();
  const { security, privacy } = runtime.services;
  const [attempt, refresh] = useState(0);
  if (!signedIn && flags.security && security)
    return (
      <Load read={() => security.challenge()}>
        {(required) =>
          required ? (
            <Page heading="Two-step sign-in" close={signIn}>
              {() => <Challenge security={security} changed={changed} />}
            </Page>
          ) : (
            children
          )
        }
      </Load>
    );
  if (signedIn && flags.privacy && privacy)
    return (
      <Load key={attempt} read={() => privacy.pending()}>
        {(pending) => {
          const deletion = pending.deletionAt;
          const done = () => {
            refresh((n) => n + 1);
            changed();
          };
          if (deletion)
            return (
              <Page heading="Cancel deletion">
                {() => (
                  <Pending privacy={privacy} deletion={deletion} done={done} changed={changed} />
                )}
              </Page>
            );
          if (flags.legal && pending.terms.length)
            return (
              <Page heading="New terms">
                {() => (
                  <Pending privacy={privacy} terms={pending.terms} done={done} changed={changed} />
                )}
              </Page>
            );
          return children;
        }}
      </Load>
    );
  return children;
}

function Challenge({ security, changed }: { security: Security; changed: () => void }) {
  const [backup, set] = useState(false);
  const act = useAction();
  return (
    <div className="tv-solo">
      <Form
        key={String(backup)}
        submit={(data) =>
          act({ run: () => security.verify(field(data, "code"), backup), after: changed })
        }
      >
        <label>
          {backup ? "Backup code" : "App code"}
          <input
            name="code"
            type="text"
            required
            autoComplete="one-time-code"
            pattern={backup ? undefined : "[0-9]{6}"}
            inputMode={backup ? "text" : "numeric"}
          />
        </label>
        <button className="tv-main">Verify</button>
      </Form>
      <button onClick={() => set(!backup)}>{backup ? "App code" : "Backup code"}</button>
    </div>
  );
}
function Pending({
  privacy,
  deletion,
  terms = [],
  done,
  changed,
}: {
  privacy: Privacy;
  deletion?: string;
  terms?: Terms[];
  done: () => void;
  changed: () => void;
}) {
  const act = useAction();
  return (
    <div className="tv-solo">
      {deletion ? (
        <>
          <p>Deletion scheduled for {date(deletion)}</p>
          <button
            className="tv-main"
            onClick={() => act({ run: () => privacy.cancel(), after: done })}
          >
            Keep account
          </button>
        </>
      ) : terms.every((t) => /^\/[a-zA-Z0-9/_-]+$/.test(t.path) && !t.path.startsWith("//")) ? (
        <Form submit={() => act({ run: () => privacy.agree(terms), after: done })}>
          {terms.map((t) => (
            <div className="tv-row" key={t.document}>
              <a href={t.path} target="_blank" rel="noreferrer">
                {t.document} · {t.version}
              </a>
              <label>
                <input type="checkbox" required aria-label={"Accept " + t.document} />
              </label>
            </div>
          ))}
          <button className="tv-main">Accept</button>
        </Form>
      ) : (
        <State state="Unavailable" />
      )}
      <button onClick={() => act({ run: signOut, after: changed })}>Sign out</button>
    </div>
  );
}
