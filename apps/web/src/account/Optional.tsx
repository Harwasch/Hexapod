import { useState } from "react";
import { encode } from "uqr";
import { DeleteAccount } from "./DeleteAccount";
import { ownsFounder } from "../scene/account";
import { date, field, useAction } from "./actions";
import type { Schema } from "./access";
import { Email, Form, Load, Toggle } from "./Controls";
import type { Workspace } from "./Organization";
import { companyProviders, socialProvider } from "./hosted";
import { enabled, runtime } from "./runtime";
import type { Plan, Privacy, Security } from "./services";

interface Options {
  workspace: Workspace;
  screen: "Security" | "Privacy" | "Plan";
  limits: Schema["Entitlements"];
  changed: () => void;
  signIn: () => void;
}
export function Optional({ workspace, screen, limits, changed, signIn }: Options) {
  const { security, privacy, plan } = runtime.services;
  if (screen === "Security" && security)
    return <SecurityPage workspace={workspace} service={security} />;
  if (screen === "Privacy" && privacy)
    return (
      <PrivacyPage workspace={workspace} service={privacy} changed={changed} signIn={signIn} />
    );
  if (screen === "Plan" && plan)
    return <PlanPage workspace={workspace} service={plan} limits={limits} />;
  return null;
}

function Authenticator({ uri, secret }: { uri: string; secret: string }) {
  const { size, data } = encode(uri, { border: 4, ecc: "M" });
  const modules = data
    .map((row, y) =>
      row.map((on, x) => (on ? "M" + String(x) + " " + String(y) + "h1v1h-1z" : "")).join(""),
    )
    .join("");
  return (
    <div className="tv-setup">
      <svg
        role="img"
        aria-label="Authenticator QR code"
        viewBox={"0 0 " + String(size) + " " + String(size)}
        shapeRendering="crispEdges"
      >
        <path d={modules} fill="var(--ground)" />
      </svg>
      <div>
        <h3>Setup key</h3>
        <code>{secret}</code>
      </div>
    </div>
  );
}

function BackupCodes({ codes, done }: { codes: string[]; done: () => void }) {
  const [saved, check] = useState(false);
  const [notice, set] = useState("");
  const lines = codes.join("\n");
  async function copy() {
    try {
      await navigator.clipboard.writeText(lines);
      set("Copied");
    } catch {
      set("Copy failed");
    }
  }
  return (
    <>
      <h2 id="tv-question" tabIndex={-1}>
        Backup codes
      </h2>
      <pre>{lines}</pre>
      <button onClick={() => void copy()}>Copy</button>
      <span className="tv-muted" role="status">
        {notice}
      </span>
      <label className="tv-saved">
        <input type="checkbox" checked={saved} onChange={(e) => check(e.target.checked)} />I saved
        my codes
      </label>
      <button className="tv-main" disabled={!saved} onClick={done}>
        Done
      </button>
    </>
  );
}
export function SecurityPage({
  workspace,
  service,
}: {
  workspace: {
    profile: Workspace["profile"];
    allowed: Pick<Workspace["allowed"], "write" | "configure" | "company">;
  };
  service: Security;
}) {
  const { allowed, profile } = workspace;
  const org = profile.organization.id;
  const flags = enabled();
  const act = useAction();
  const [password, setPassword] = useState("");
  const [setup, set] = useState<Awaited<ReturnType<Security["enroll"]>>>();
  const change = (action: Parameters<Security["change"]>[1], confirm?: string) =>
    act({
      run: () => service.change(org, action),
      confirm,
      success: action.type === "email" ? "Check both inboxes" : "Saved",
    });
  return (
    <Load read={() => service.read(org)}>
      {(data) => {
        const policy = data.policy;
        const link = service.link?.bind(service);
        return (
          <>
            {!data.missing && allowed.write && (
              <>
                <details>
                  <summary>Change email</summary>
                  <Form
                    submit={(f) =>
                      change({ type: "email", email: field(f, "email") }, "Change email?")
                    }
                  >
                    <Email />
                    <button>Change</button>
                  </Form>
                </details>
                <details>
                  <summary>Change password</summary>
                  <Form
                    submit={(f) =>
                      change(
                        {
                          type: "password",
                          password: field(f, "current", false),
                          next: field(f, "new", false),
                        },
                        "End other sessions and change password?",
                      )
                    }
                  >
                    <label>
                      Current password
                      <input
                        type="password"
                        required
                        name="current"
                        autoComplete="current-password"
                      />
                    </label>
                    <label>
                      New password
                      <input type="password" required name="new" autoComplete="new-password" />
                    </label>
                    <button>Change</button>
                  </Form>
                </details>
              </>
            )}
            {allowed.write &&
              link &&
              [
                ...(socialProvider("google") ? ["google"] : []),
                ...companyProviders()
                  .filter((p) => p.id === data.provider)
                  .map((p) => p.id),
              ]
                .filter(
                  (provider) =>
                    !data.missing ||
                    (data.missing === "company_login_required" && provider === data.provider),
                )
                .map((provider) => {
                  const name = provider === "google" ? "Google" : (policy?.company ?? "Company");
                  return (
                    <div className="tv-row" key={provider}>
                      <button onClick={() => act({ run: () => link(org, provider, false) })}>
                        Link {name}
                      </button>
                      {!data.missing && (
                        <button
                          onClick={() =>
                            act({
                              confirm: "Unlink " + name + "?",
                              run: () => link(org, provider, true),
                            })
                          }
                        >
                          Unlink {name}
                        </button>
                      )}
                    </div>
                  );
                })}
            {(!data.missing || data.missing === "two_step_required") && (
              <>
                {" "}
                <h2>Two-step login</h2>
                {service.link && allowed.write && !setup && (
                  <label>
                    Password (if set)
                    <input
                      type="password"
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                    />
                  </label>
                )}
                {data.twoStep ? (
                  <div className="tv-row">
                    On
                    {!data.missing && allowed.write && !policy?.requireTwoStep && (
                      <button
                        onClick={() =>
                          change(
                            { type: "disable", ...(password ? { password } : {}) },
                            "Turn off two-step login?",
                          )
                        }
                      >
                        Turn off
                      </button>
                    )}
                  </div>
                ) : !allowed.write ? (
                  <p>Off</p>
                ) : setup ? (
                  <>
                    <Authenticator uri={setup.uri} secret={setup.secret} />
                    <Form
                      submit={(f) =>
                        act({
                          run: () =>
                            service.change(org, { type: "enable", code: field(f, "code") }),
                          finish: (done) => <BackupCodes codes={setup.backupCodes} done={done} />,
                        })
                      }
                    >
                      <label>
                        App code
                        <input
                          name="code"
                          required
                          inputMode="numeric"
                          pattern="[0-9]{6}"
                          autoComplete="one-time-code"
                        />
                      </label>
                      <button className="tv-main">Verify</button>
                    </Form>
                  </>
                ) : (
                  <button
                    className="tv-main"
                    onClick={() =>
                      act({
                        run: async () => {
                          const enrollment = await service.enroll(org, password);
                          setPassword("");
                          if (
                            !enrollment.uri.startsWith("otpauth://totp/") ||
                            enrollment.uri.length > 1024 ||
                            !enrollment.secret ||
                            !enrollment.backupCodes.length
                          )
                            throw Error();
                          set(enrollment);
                        },
                        after: () => undefined,
                      })
                    }
                  >
                    Set up
                  </button>
                )}
                <h2>Passkeys</h2>
                {!data.passkeys.length && <p>No passkeys</p>}
                {data.passkeys.map((key) => (
                  <div className="tv-row" key={key.id}>
                    {key.name}
                    {!data.missing &&
                      allowed.write &&
                      (!policy?.requireCompany || key.removable) && (
                        <button
                          aria-label={"Remove " + key.name}
                          onClick={() =>
                            change(
                              { type: "removePasskey", id: key.id },
                              "Remove " + key.name + "?",
                            )
                          }
                        >
                          Remove
                        </button>
                      )}
                  </div>
                ))}
                {allowed.write && (
                  <button
                    className={data.twoStep ? "tv-main" : undefined}
                    onClick={() => change({ type: "addPasskey" })}
                  >
                    Add passkey
                  </button>
                )}
              </>
            )}{" "}
            {!data.missing && (
              <>
                {" "}
                <h2>Sessions</h2>
                {!data.sessions.length && <p>No sessions</p>}
                {data.sessions.map((s) => (
                  <div key={s.id} className="tv-row">
                    {s.name}
                    {!s.current && allowed.write && (
                      <button
                        aria-label={"Revoke " + s.name}
                        onClick={() =>
                          change({ type: "revokeSession", id: s.id }, "Sign out " + s.name + "?")
                        }
                      >
                        Revoke
                      </button>
                    )}
                  </div>
                ))}
              </>
            )}{" "}
            {!data.missing && allowed.configure && policy && (
              <>
                <h2>Organization</h2>
                <Toggle
                  label="Require two-step login"
                  on={policy.requireTwoStep}
                  change={() =>
                    change(
                      { type: "requireTwoStep", enabled: !policy.requireTwoStep },
                      "Change two-step policy?",
                    )
                  }
                />
                {flags.sso && allowed.company && policy.company && policy.recoveryReady && (
                  <Toggle
                    label="Require company login"
                    on={policy.requireCompany}
                    change={() =>
                      change(
                        { type: "requireCompany", enabled: !policy.requireCompany },
                        "Change login for " + (policy.company ?? "") + "?",
                      )
                    }
                  />
                )}
                {flags.scim && policy.directory && (
                  <div className="tv-row">
                    Directory<span>{policy.directory}</span>
                  </div>
                )}
              </>
            )}
          </>
        );
      }}
    </Load>
  );
}

function PrivacyPage({
  signIn,
  workspace,
  service,
  changed,
}: {
  workspace: Workspace;
  signIn: () => void;
  service: Privacy;
  changed: () => void;
}) {
  const { allowed, profile } = workspace;
  const org = profile.organization.id;
  const act = useAction();
  const change = (action: Parameters<Privacy["change"]>[1], confirm?: string) =>
    act({
      run: () => service.change(org, action),
      confirm,
      success: "Saved",
    });
  return (
    <Load read={() => service.read(org)}>
      {(data) => {
        const { support, deletion } = data;
        const job = data.export;
        return (
          <>
            {allowed.write ? (
              <>
                <Toggle
                  label="Recording"
                  on={data.recording}
                  change={() =>
                    change({
                      type: "recording",
                      version: data.versions?.recording,
                      enabled: !data.recording,
                    })
                  }
                />
                {(["provider", "openai", "drawProvider"] as const).map((type) => {
                  const provider = data[type];
                  return provider?.name.trim() ? (
                    <Toggle
                      key={type}
                      label={provider.name}
                      on={provider.enabled}
                      change={() =>
                        change({ type, version: data.versions?.[type], enabled: !provider.enabled })
                      }
                    />
                  ) : null;
                })}
              </>
            ) : (
              <div className="tv-row">
                Recording<span>{data.recording ? "On" : "Off"}</span>
              </div>
            )}
            <h2>My data</h2>
            {job && (
              <div className="tv-row">
                {job.state}
                {job.expiresAt && <span className="tv-muted">{date(job.expiresAt)}</span>}
              </div>
            )}
            {job?.state === "Ready" &&
              job.parts.map((part, i) => (
                <button
                  className={i === 0 ? "tv-main" : undefined}
                  key={part}
                  onClick={() => act({ run: () => service.download(part), after: () => undefined })}
                >
                  Download {i + 1}
                </button>
              ))}
            {(allowed.write || service.ownershipChoices) && job?.state !== "Preparing" && (
              <button
                className={job?.parts.length ? undefined : "tv-main"}
                onClick={() => change({ type: "export" })}
              >
                Request export
              </button>
            )}
            {job?.state === "Preparing" && (
              <button onClick={() => act({ run: () => Promise.resolve() })}>Refresh</button>
            )}
            {allowed.retention && (
              <>
                <h2>Retention</h2>
                <label>
                  Raw recordings
                  <select
                    value={data.retention ?? ""}
                    onChange={(e) => {
                      const days =
                        ([30, 90, 365] as const).find((n) => String(n) === e.target.value) ?? null;
                      change(
                        { type: "retention", days },
                        days
                          ? "Delete recordings after " + String(days) + " days?"
                          : "Keep until deleted?",
                      );
                    }}
                  >
                    <option value="">Until deleted</option>
                    {[30, 90, 365].map((n) => (
                      <option key={n} value={n}>
                        {n} days
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
            {allowed.team && support && (
              <>
                <h2>Support access</h2>
                {allowed.write && (
                  <Form
                    submit={(f) =>
                      change(
                        {
                          type: "support",
                          place: field(f, "place") || null,
                          hours: field(f, "hours") === "72" ? 72 : 24,
                        },
                        "Grant support access?",
                      )
                    }
                  >
                    <label>
                      Place
                      <select name="place">
                        <option value="">All places</option>
                        {support.places.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Duration
                      <select name="hours">
                        <option value="24">24 hours</option>
                        <option value="72">72 hours</option>
                      </select>
                    </label>
                    <button>Grant</button>
                  </Form>
                )}
                {support.grants.map((g) => (
                  <div key={g.id} className="tv-row">
                    <div>
                      {g.name}
                      <div className="tv-muted">{date(g.expiresAt)}</div>
                    </div>
                    {allowed.write && (
                      <button
                        onClick={() =>
                          change({ type: "revoke", id: g.id }, "Revoke support access?")
                        }
                      >
                        Revoke
                      </button>
                    )}
                  </div>
                ))}
                <h3>Visits</h3>
                {support.visits.length ? (
                  support.visits.map((v) => (
                    <div key={v.id} className="tv-row">
                      {v.name}
                      <span className="tv-muted">{date(v.at)}</span>
                    </div>
                  ))
                ) : (
                  <p>No visits</p>
                )}
              </>
            )}
            {service.ownershipChoices && (
              <DeleteAccount
                workspace={workspace}
                signIn={signIn}
                {...(deletion && { impact: [...deletion.items, date(deletion.eraseAt)] })}
              />
            )}
            {!service.ownershipChoices && allowed.write && deletion && !ownsFounder() && (
              <button
                className="tv-logout tv-delete"
                onClick={() =>
                  act({
                    confirm: "Delete account?",
                    label: "Delete account",
                    impact: [...deletion.items, date(deletion.eraseAt)],
                    run: () => service.change(org, { type: "delete" }),
                    after: changed,
                  })
                }
              >
                Delete account
              </button>
            )}
          </>
        );
      }}
    </Load>
  );
}

function PlanPage({
  workspace,
  service,
  limits,
}: {
  workspace: Workspace;
  service: Plan;
  limits: Schema["Entitlements"];
}) {
  const org = workspace.profile.organization.id;
  const act = useAction();
  const open = (value: Parameters<Plan["open"]>[1]) =>
    act({ run: () => service.open(org, value), after: () => undefined });
  const names = {
    storageBytes: "Storage",
    dailyBuilds: "Daily builds",
    dailyScans: "Daily scans",
    places: "Places",
    seats: "Seats",
  };
  return (
    <Load read={() => service.read(org)}>
      {(data) => (
        <>
          <div className="tv-row">
            {limits.plan}
            <span>{data.status}</span>
          </div>
          {data.trialEnds && <p>Trial ends {date(data.trialEnds)}</p>}
          {data.graceEnds && <p>Read only from {date(data.graceEnds)}</p>}
          {data.cancelAt && <p>Ends {date(data.cancelAt)}</p>}
          {!workspace.profile.organization.suspended && data.portal && (
            <button className="tv-main" onClick={() => open({ type: "portal" })}>
              Manage
            </button>
          )}
          <h2>Usage</h2>
          {(Object.keys(names) as (keyof typeof names)[]).map((key) => {
            const used = data.usage[key],
              limit = limits[key];
            const percent = limit ? Math.floor((100 * used) / limit) : 0;
            const format = (n: number) =>
              key === "storageBytes" ? String(Number((n / 1e9).toPrecision(3))) + " GB" : String(n);
            return (
              <div key={key} className="tv-usage">
                <div className="tv-row">
                  <span>{names[key]}</span>
                  <span>
                    {format(used)} / {limit === null ? "Unlimited" : format(limit)}
                  </span>
                </div>
                {limit !== null && limit > 0 && (
                  <progress aria-label={names[key]} max={limit} value={used} />
                )}
                {percent >= 80 && <div role="status">{percent}% used</div>}
              </div>
            );
          })}
          {workspace.allowed.write &&
            data.offers
              .filter((o) => o.price.trim())
              .map((o) => (
                <div className="tv-row" key={o.id}>
                  {o.name} · {o.price}
                  <button onClick={() => open({ type: "checkout", id: o.id })}>Choose</button>
                </div>
              ))}
          <h2>Invoices</h2>
          {data.invoices.length ? (
            data.invoices.map((i) => (
              <button key={i.id} onClick={() => open({ type: "invoice", id: i.id })}>
                {i.name}
              </button>
            ))
          ) : (
            <p>No invoices</p>
          )}
        </>
      )}
    </Load>
  );
}
