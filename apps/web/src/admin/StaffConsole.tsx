import { useEffect, useRef, useState, type ReactNode, type SubmitEvent } from "react";
import { Building2, Flag, Inbox, Search, UsersRound } from "lucide-react";
import { formatBytes, formatCost, formatDate, shortId } from "./format";
import {
  Denied,
  login,
  run,
  type Action,
  type Command,
  type Customer,
  type Person,
  type Screen,
  type Session,
  type Summary,
} from "./staffApi";
import "./staff.css";

type Ask = (command: Command) => void;
const reasons = [
  "support",
  "billing",
  "abuse",
  "recovery",
  "scim",
  "suspension",
  "privacy",
  "access",
];

function Reason({ action }: { action?: Action }) {
  const choices =
    action === "assign"
      ? ["recovery", "scim", "suspension"]
      : action === "retire"
        ? ["customer_request", "scim", "suspension"]
        : reasons;
  return (
    <label>
      Reason
      <select required name="reason" defaultValue="">
        <option value="" disabled>
          Choose
        </option>
        {choices.map((value) => (
          <option key={value} value={value}>
            {value === "customer_request"
              ? "Customer request"
              : value === "scim"
                ? "SCIM"
                : value.slice(0, 1).toUpperCase() + value.slice(1)}
          </option>
        ))}
      </select>
    </label>
  );
}

function SignIn({ enter }: { enter: (session: Session) => void }) {
  const [reason, setReason] = useState("");
  const [backup, setBackup] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    function field(name: string) {
      const value = data.get(name);
      return typeof value === "string" ? value : "";
    }
    setPending(true);
    setError("");
    try {
      if (reason) {
        await login(reason, enter).challenge.verify(backup ? "backup" : "totp", field("code"));
      } else {
        const selected = field("reason");
        const result = await login(selected, enter).signIn("email", {
          email: field("email"),
          password: field("password"),
        });
        if (result === "challenge") setReason(selected);
      }
    } catch (cause) {
      if (cause instanceof Denied) setReason("");
      setError(navigator.onLine ? "Sign-in failed" : "Offline");
    } finally {
      setPending(false);
    }
  }
  return (
    <form className="admin-card staff-login" onSubmit={(e) => void submit(e)}>
      <h1>Staff sign-in</h1>
      {reason ? (
        <>
          <label>
            {backup ? "Backup code" : "App code"}
            <input
              key={String(backup)}
              required
              autoComplete="one-time-code"
              name="code"
              inputMode={backup ? "text" : "numeric"}
            />
          </label>
          <button type="button" onClick={() => setBackup(!backup)}>
            {backup ? "Use app code" : "Use backup code"}
          </button>
          <button type="button" onClick={() => setReason("")}>
            Back
          </button>
        </>
      ) : (
        <>
          <label>
            Email
            <input required name="email" type="email" autoComplete="username" />
          </label>
          <label>
            Password
            <input required name="password" type="password" autoComplete="current-password" />
          </label>
          <Reason />
        </>
      )}
      {error && <div role="alert">{error}</div>}
      <button className="primary" disabled={pending}>
        {pending ? "Signing in…" : reason ? "Verify" : "Sign in"}
      </button>
    </form>
  );
}

function Confirm({
  command,
  close,
  submit,
}: {
  command: Command;
  close: () => void;
  submit: (form: FormData) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  const { action, label, target, payments } = command;
  const [reference, choose] = useState("");
  const payment = payments?.find((p) => p.reference === reference);
  return (
    <dialog className="admin-card" ref={ref} onCancel={close} aria-labelledby="action">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          submit(new FormData(event.currentTarget));
        }}
      >
        <h2 id="action">{label}</h2>
        {target && <strong>{target}</strong>}
        {action === "role" && (
          <>
            {!command.data?.personId && (
              <label>
                Person ID
                <input name="personId" required />
              </label>
            )}
            <label>
              Role
              <select name="role" defaultValue="support">
                <option value="support">Support</option>
                <option value="operator">Operator</option>
                <option value="admin">Admin</option>
                {command.data?.personId && <option value="">Remove</option>}
              </select>
            </label>
          </>
        )}
        {(action === "credit" || action === "refund") && (
          <>
            <label>
              Payment
              <select
                name="reference"
                required
                value={reference}
                onChange={(e) => choose(e.target.value)}
              >
                <option value="">Choose payment</option>
                {payments?.map((p) => (
                  <option key={p.reference} value={p.reference}>
                    {p.name} · {p.currency} {(p.available / 10 ** p.decimals).toFixed(p.decimals)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Amount {payment?.currency}
              <input
                key={reference}
                inputMode="decimal"
                name="amount"
                disabled={!payment}
                required
              />
            </label>
          </>
        )}
        <Reason action={action} />
        <div className="staff-line">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary">{label}</button>
        </div>
      </form>
    </dialog>
  );
}

function Section({ name, children }: { name: string; children: ReactNode }) {
  return (
    <section className="admin-card">
      <h2>{name}</h2>
      {Array.isArray(children) && children.length === 0 ? "None" : children}
    </section>
  );
}
function state(org: Summary) {
  if (org.deletedAt) return "Deletion requested · " + formatDate(org.deletedAt);
  return [org.suspendedAt ? "Suspended" : "Active", org.ownerRequired ? "Owner needed" : ""]
    .filter(Boolean)
    .join(" · ");
}

function personName(p: Person) {
  return p.email ?? (p.name || p.id);
}

function Details({ org, session, ask }: { org: Customer; session: Session; ask: Ask }) {
  const active = !org.deletedAt && !org.suspendedAt;
  const data = { organizationId: org.id };
  function button(
    action: Action,
    label: string,
    extra: Record<string, string> = {},
    target = org.name,
  ) {
    return (
      session.actions.includes(action) && (
        <button
          onClick={() =>
            ask({ action, label, data: { ...data, ...extra }, target, payments: org.payments })
          }
        >
          {label}
        </button>
      )
    );
  }
  return (
    <>
      <section className="admin-card">
        <div className="staff-line">
          <div className="staff-grow">
            <h2>{org.name}</h2>
            {org.kind} · {state(org)}
            <code>{org.id}</code>
          </div>
          {!org.deletedAt &&
            (org.suspendedAt ? button("restore", "Restore") : button("suspend", "Suspend"))}
          {org.adjustmentUncertain && <span role="status">Not certain</span>}
          {!org.deletedAt && org.adjustments && !!org.payments?.length && (
            <>
              {button("credit", "Grant credit")}
              {button("refund", "Refund")}
            </>
          )}
        </div>
        <dl>
          {Object.entries({
            Plan: org.plan,
            "Counted storage": formatBytes(org.storageBytes),
            Generated: formatBytes(org.generatedBytes),
            "Builds · 24 h": org.dailyBuilds,
            "Scans · 24 h": org.dailyScans,
          }).map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <div className="staff-grid">
        <Section name="People">
          {org.people.map((p) => (
            <div className="staff-row" key={p.id}>
              <div className="staff-grow">
                <strong>{personName(p)}</strong> · {p.role}
                <code>{p.id}</code>
                {p.deletedAt && "Deletion requested"}
              </div>
              {!org.deletedAt && !p.deletedAt && p.id !== session.personId && (
                <>
                  {org.ownerRequired &&
                    button("assign", "Assign Owner", { personId: p.id }, personName(p))}
                  {org.kind === "personal" &&
                    p.role === "owner" &&
                    button("retire", "Delete account", { personId: p.id }, personName(p))}
                </>
              )}
            </div>
          ))}
        </Section>
        <Section name="Invites">
          {org.invites.map((i) => (
            <div key={i.id} className="staff-row">
              <span className="staff-grow">
                {i.email} · {i.role}
              </span>
              {active && button("resend", "Resend", { inviteId: i.id }, i.email)}
            </div>
          ))}
        </Section>
        <Section name="Places">
          {org.places.map((id) => (
            <div key={id} className="staff-row">
              <code className="staff-grow">{id}</code>
              {active && button("visit", "Open place", { placeId: id }, id)}
            </div>
          ))}
        </Section>
        <Section name="Builds">
          {org.builds.map((b) => (
            <div className="staff-row" key={b.id}>
              <span className="staff-grow">
                {b.recipe} · {shortId(b.id)}
                <code>{formatDate(b.createdAt)}</code>
              </span>
              {b.status} · {formatCost(b.costUsd)}
            </div>
          ))}
        </Section>
      </div>
    </>
  );
}

function Results({ screen, session, ask }: { screen: Screen; session: Session; ask: Ask }) {
  function open(id: string, name: string) {
    ask({ action: "customer", label: "View customer", target: name, data: { organizationId: id } });
  }
  switch (screen.view) {
    case "home":
      return null;
    case "done":
    case "visit": {
      const id = screen.organizationId;
      return (
        <section className="admin-card">
          {screen.view === "done" ? (
            <h2>Done</h2>
          ) : (
            <>
              <h2>{screen.place.scene.name}</h2>
              {screen.place.thumbnail && (
                <img src={"data:image/jpeg;base64," + screen.place.thumbnail} alt="Place preview" />
              )}
              <p>
                Version {screen.place.scene.version} · {screen.place.scene.visitCount ?? 0} scans ·{" "}
                {formatDate(screen.place.scene.createdAt)}
              </p>
            </>
          )}
          {id && <button onClick={() => open(id, id)}>View customer</button>}
        </section>
      );
    }
    case "customer":
      return <Details org={screen.customer} session={session} ask={ask} />;
    case "directory":
      return (
        <section className="admin-card">
          <div className="staff-line">
            <h2 className="staff-grow">Staff</h2>
            <button onClick={() => ask({ action: "role", label: "Add staff" })}>Add staff</button>
          </div>
          {screen.rows.map((p) => (
            <div className="staff-row" key={p.id}>
              <span className="staff-grow">
                {personName(p)} · {p.role}
              </span>
              {p.id !== session.personId && (
                <button
                  onClick={() =>
                    ask({
                      action: "role",
                      label: "Change role",
                      target: personName(p),
                      data: { personId: p.id },
                    })
                  }
                >
                  Change role
                </button>
              )}
            </div>
          ))}
        </section>
      );
    default: {
      const title =
        screen.view === "find"
          ? "Customers"
          : screen.view === "requests"
            ? "Scan requests"
            : "Reports";
      const page = (offset: number) =>
        ask({
          action: screen.view,
          label: title,
          data: screen.view === "find" ? { offset, query: screen.query } : { offset },
        });
      return (
        <section className="admin-card">
          <h2>{title}</h2>
          {!screen.rows.length && "No results"}
          {screen.view === "find"
            ? screen.rows.map((org) => (
                <div className="staff-row" key={org.id}>
                  <div className="staff-grow">
                    <strong>{org.name}</strong> · {state(org)}
                    <code>{org.id}</code>
                  </div>
                  <button onClick={() => open(org.id, org.name)}>View customer</button>
                </div>
              ))
            : screen.rows.map((row) => (
                <article className="staff-row" key={row.id}>
                  <div className="staff-grow">
                    <strong>{"place" in row ? row.place : row.name}</strong> {row.email}
                    <p>{"reason" in row ? row.reason : row.notes}</p>
                    {"videoReceivedAt" in row && row.videoReceivedAt && "Video received"}
                  </div>
                  <code>{formatDate(row.createdAt)}</code>
                </article>
              ))}
          <div className="staff-line">
            {screen.offset > 0 && (
              <button onClick={() => page(screen.offset - 50)}>Previous</button>
            )}
            {screen.rows.length === 50 && (
              <button onClick={() => page(screen.offset + 50)}>Next</button>
            )}
          </div>
        </section>
      );
    }
  }
}

function Workspace({ session, leave }: { session: Session; leave: () => void }) {
  const [command, ask] = useState<Command>();
  const [screen, setScreen] = useState<Screen>({ view: "home" });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [offline, setOffline] = useState(!navigator.onLine);
  useEffect(() => {
    const sync = () => setOffline(!navigator.onLine);
    const timer = window.setTimeout(leave, 15 * 60 * 1000);
    window.addEventListener("offline", sync);
    window.addEventListener("online", sync);
    window.addEventListener("pagehide", leave);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("offline", sync);
      window.removeEventListener("online", sync);
      window.removeEventListener("pagehide", leave);
    };
  }, [leave]);
  async function execute(form: FormData) {
    if (!command || pending) return;
    ask(undefined);
    setError("");
    setPending(true);
    try {
      setScreen(await run(session, command, form));
    } catch (cause) {
      if (cause instanceof Denied) {
        leave();
        return;
      }
      setError(
        cause instanceof TypeError
          ? "Offline"
          : cause instanceof Error
            ? cause.message
            : "Request failed",
      );
    } finally {
      setPending(false);
    }
  }
  return (
    <>
      <fieldset disabled={pending || offline}>
        <nav className="admin__bar" aria-label="Console">
          <h1 className="staff-grow">Staff console</h1>
          <button
            aria-pressed={["home", "find", "customer", "visit"].includes(screen.view)}
            onClick={() => {
              setScreen({ view: "home" });
              setError("");
            }}
          >
            <Building2 /> Customers
          </button>
          <button
            aria-pressed={screen.view === "reports"}
            onClick={() => ask({ action: "reports", label: "Reports" })}
          >
            <Flag /> Reports
          </button>
          <button
            aria-pressed={screen.view === "requests"}
            onClick={() => ask({ action: "requests", label: "Scan requests" })}
          >
            <Inbox /> Scan requests
          </button>
          {session.actions.includes("directory") && (
            <button
              aria-pressed={screen.view === "directory"}
              onClick={() => ask({ action: "directory", label: "Staff" })}
            >
              <UsersRound /> Staff
            </button>
          )}
        </nav>
        {screen.view !== "reports" && screen.view !== "requests" && screen.view !== "directory" && (
          <form
            className="staff-line"
            onSubmit={(event) => {
              event.preventDefault();
              if (query.trim().length >= 3)
                ask({ action: "find", label: "Find customer", data: { query: query.trim() } });
            }}
          >
            <input
              className="staff-grow"
              type="search"
              required
              aria-label="Find customer"
              placeholder="Name, email or organization ID"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button className="primary">
              <Search /> Find
            </button>
          </form>
        )}
        {error && <div role="alert">{error}</div>}
        <div aria-live="polite">
          {pending ? (
            <div role="status">Loading…</div>
          ) : (
            <Results screen={screen} session={session} ask={ask} />
          )}
        </div>
      </fieldset>
      {offline && <div role="alert">Offline</div>}
      {command && (
        <Confirm
          command={command}
          close={() => ask(undefined)}
          submit={(form) => void execute(form)}
        />
      )}
    </>
  );
}

export function StaffConsole() {
  const [session, setSession] = useState<Session>();
  const leave = () => setSession(undefined);
  function signOut() {
    leave();
    void login("", () => undefined)
      .signOut()
      .catch(() => undefined);
  }
  return (
    <main className="admin staff">
      <header className="product-bar">
        <span className="product-bar__brand">
          <span className="product-bar__mark" aria-hidden="true" />
          Teloverse
        </span>
        {session && (
          <>
            <span className="staff-grow">{session.role}</span>
            <button onClick={signOut}>Sign out</button>
          </>
        )}
      </header>
      {session ? <Workspace session={session} leave={leave} /> : <SignIn enter={setSession} />}
    </main>
  );
}
