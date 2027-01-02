import { LeaveHome } from "./LeaveHome";
import { useState } from "react";
import { Check, ChevronRight } from "lucide-react";
import { canManage, type Access, type Role, type Schema } from "./access";
import { date, field, title, useAction } from "./actions";
import { Email, Form, Load, Name, Toggle } from "./Controls";
import { type Client, shareUrl } from "./api";

export interface Workspace {
  profile: Schema["MyProfile"];
  api: Client;
  allowed: Access;
  select: (id?: string) => Promise<void>;
}
export function Account({ workspace, choose }: { workspace: Workspace; choose: () => void }) {
  const act = useAction();
  const { profile, api, allowed, select } = workspace;
  const org = profile.organization;
  return (
    <>
      <div className="tv-person">
        <span aria-hidden>{profile.name.charAt(0).toUpperCase()}</span>
        <div>
          {profile.name}
          <div className="tv-muted">{profile.email}</div>
        </div>
      </div>
      {allowed.write && (
        <Form
          submit={(data) => act({ run: () => api.rename(field(data, "name")), success: "Saved" })}
        >
          <Name value={profile.name} />
          <button className="tv-main">Save</button>
        </Form>
      )}
      <h2>Organization</h2>
      <button
        className="tv-row"
        aria-label={org.name + " " + (org.suspended ? "Suspended" : title(org.role))}
        onClick={choose}
      >
        {org.name}
        <span className="tv-muted">{org.suspended ? "Suspended" : title(org.role)}</span>
        <ChevronRight aria-hidden />
      </button>
      <LeaveHome workspace={workspace} />
      {org.kind === "team" && allowed.write && !allowed.team && (
        <button
          onClick={() =>
            act({
              confirm: "Leave " + org.name + "?",
              label: "Leave",
              run: async () => {
                await api.leave();
                await select();
              },
            })
          }
        >
          Leave team
        </button>
      )}
    </>
  );
}

export function Organizations({ workspace }: { workspace: Workspace }) {
  const { api, profile, allowed, select } = workspace;
  const act = useAction();
  return (
    <Load read={api.organizations}>
      {(rows) => (
        <>
          {rows.length === 0 && <p>No organizations</p>}
          {rows.map((row) =>
            row.purgeAfter ? (
              <div className="tv-row" key={row.id}>
                <div>
                  <span>{row.name}</span>
                  <div className="tv-muted">{date(row.purgeAfter)}</div>
                </div>
                {row.kind === "team" &&
                  row.role === "owner" &&
                  !row.suspended &&
                  Date.parse(row.purgeAfter) > Date.now() && (
                    <button
                      onClick={() =>
                        act({
                          confirm: "Restore " + row.name + "?",
                          label: "Restore",
                          impact: ["Places return.", "Keys and support access stay off."],
                          run: () => api.cancelDeletion(row.id),
                        })
                      }
                    >
                      Cancel deletion
                    </button>
                  )}
              </div>
            ) : row.id === profile.organization.id ? (
              <div className="tv-row" key={row.id}>
                {row.name}
                <Check aria-label="Current" />
              </div>
            ) : (
              <button
                className="tv-row"
                key={row.id}
                onClick={() => act({ run: () => select(row.id) })}
              >
                {row.name}
                <span className="tv-muted">{title(row.role)}</span>
                <ChevronRight aria-hidden />
              </button>
            ),
          )}
          {allowed.write && (
            <>
              <h2>New team</h2>
              <Form
                submit={(data) =>
                  act({ run: async () => select((await api.create(field(data, "name"))).id) })
                }
              >
                <Name />
                <button className="tv-main">Create</button>
              </Form>
            </>
          )}
        </>
      )}
    </Load>
  );
}

function Roles({ roles }: { roles: Role[] }) {
  return (
    <>
      {roles.map((role) => (
        <option key={role} value={role}>
          {title(role)}
        </option>
      ))}
    </>
  );
}
const durations = [7, 30, 90, 365] as const;
function Days({ max = 365 }: { max?: number }) {
  return durations
    .filter((n) => n <= max)
    .map((n) => (
      <option key={n} value={n}>
        {n} days
      </option>
    ));
}
export function Team({ workspace, signIn }: { workspace: Workspace; signIn: () => void }) {
  const { api, profile, allowed, select } = workspace;
  const act = useAction();
  const org = profile.organization;
  return (
    <Load read={() => Promise.all([api.members(), api.invites()])}>
      {([members, invites]) => {
        const others = members.filter((m) => m.id !== profile.id);
        const owners = members.filter((m) => m.role === "owner").length;
        return (
          <>
            {allowed.write && (
              <Form
                submit={(data) => {
                  const role = allowed.roles.find((r) => r === field(data, "role"));
                  if (role)
                    act({ run: () => api.invite(field(data, "email"), role), success: "Invited" });
                }}
              >
                <Email />
                <label>
                  Role
                  <select name="role">
                    <Roles roles={allowed.roles} />
                  </select>
                </label>
                <button className="tv-main">Invite</button>
              </Form>
            )}
            <h2>Members</h2>
            {!members.length && <p>No members</p>}
            {members.map((m) => {
              const name = m.name || (m.email ?? "Member");
              const self = m.id === profile.id;
              return (
                <div key={m.id} className="tv-row">
                  <div>
                    {name}
                    <div className="tv-muted">{m.email}</div>
                  </div>
                  {canManage(allowed, m.role, owners) ? (
                    <>
                      <select
                        aria-label={"Role for " + name}
                        value={m.role}
                        onChange={(e) => {
                          const role = allowed.roles.find((r) => r === e.target.value);
                          if (role)
                            act({
                              confirm: "Make " + name + " " + title(role) + "?",
                              run: () => api.role(m.id, role),
                            });
                        }}
                      >
                        <Roles roles={allowed.roles} />
                      </select>
                      {!self && (
                        <button
                          aria-label={"Remove " + name}
                          onClick={() =>
                            act({
                              confirm: "Remove " + name + "?",
                              label: "Remove",
                              run: () => api.remove(m.id),
                            })
                          }
                        >
                          Remove
                        </button>
                      )}
                    </>
                  ) : (
                    <span className="tv-muted">{title(m.role)}</span>
                  )}
                </div>
              );
            })}
            <h2>Invitations</h2>
            {!invites.length && <p>No invitations</p>}
            {invites.map((i) => (
              <div key={i.id} className="tv-row">
                <div>
                  {i.email}
                  <div className="tv-muted">
                    {title(i.role)} · {date(i.expiresAt)}
                  </div>
                </div>
                {allowed.roles.includes(i.role) && (
                  <>
                    <button
                      aria-label={"Resend to " + i.email}
                      onClick={() => act({ run: () => api.resend(i.id), success: "Sent" })}
                    >
                      Resend
                    </button>
                    <button
                      aria-label={"Revoke " + i.email}
                      onClick={() =>
                        act({
                          confirm: "Revoke " + i.email + "?",
                          label: "Revoke",
                          run: () => api.revoke(i.id),
                        })
                      }
                    >
                      Revoke
                    </button>
                  </>
                )}
              </div>
            ))}
            {allowed.configure && (
              <>
                <h2>Organization</h2>
                <Form
                  submit={(data) =>
                    act({
                      run: () => api.configure({ name: field(data, "name") }),
                      success: "Saved",
                    })
                  }
                >
                  <Name value={org.name} />
                  <button>Rename</button>
                </Form>
                <Toggle
                  label="Allow links"
                  on={org.linksAllowed}
                  change={() =>
                    act({
                      confirm: org.linksAllowed ? "Revoke all links?" : undefined,
                      impact: org.linksAllowed
                        ? [
                            "Shared links stop working.",
                            "View keys and camera codes with view access are revoked.",
                          ]
                        : undefined,
                      run: () => api.configure({ linksAllowed: !org.linksAllowed }),
                    })
                  }
                />
                {org.linksAllowed && (
                  <label className="tv-duration">
                    Maximum link duration
                    <select
                      value={org.maxLinkDays ?? 90}
                      onChange={(e) => {
                        const maxLinkDays = durations.find((n) => String(n) === e.target.value);
                        if (maxLinkDays)
                          act({
                            confirm:
                              maxLinkDays < (org.maxLinkDays ?? 90)
                                ? "Shorten existing links to " + String(maxLinkDays) + " days?"
                                : undefined,
                            label: "Shorten",
                            run: () => api.configure({ maxLinkDays }),
                            success: "Saved",
                          });
                      }}
                    >
                      <Days />
                    </select>
                  </label>
                )}
                {org.kind === "team" && (
                  <>
                    {!!others.length && (
                      <Form
                        submit={(data) => {
                          const next = others.find((m) => m.id === field(data, "owner"));
                          if (!next) return;
                          const name = next.name || (next.email ?? "Member");
                          act({
                            confirm: "Transfer " + org.name + "?",
                            label: "Transfer",
                            impact: [
                              name + " becomes Owner.",
                              "You become Admin.",
                              "Your pending invitations and place keys are revoked.",
                            ],
                            signIn,
                            run: () => api.transfer(next.id),
                          });
                        }}
                      >
                        <label>
                          New owner
                          <select required name="owner" defaultValue="">
                            <option value="" disabled>
                              Choose member
                            </option>
                            {others.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.name || (m.email ?? "Member")}
                              </option>
                            ))}
                          </select>
                        </label>
                        <button>Transfer</button>
                      </Form>
                    )}
                    <button
                      className="tv-logout"
                      onClick={() =>
                        act({
                          confirm: "Delete " + org.name + "?",
                          label: "Delete organization",
                          signIn,
                          impact: [
                            "Members lose access.",
                            "Keys and support access are revoked.",
                            "The organization and its places are erased in 7 days.",
                          ],
                          run: async () => {
                            await api.deleteOrganization();
                            await select();
                          },
                        })
                      }
                    >
                      Delete organization
                    </button>
                  </>
                )}
              </>
            )}
            <LeaveHome workspace={workspace} owners={owners} />
            {org.kind === "team" && canManage(allowed, org.role, owners) && (
              <button
                onClick={() =>
                  act({
                    confirm: "Leave " + org.name + "?",
                    label: "Leave",
                    run: async () => {
                      await api.leave();
                      await select();
                    },
                  })
                }
              >
                Leave team
              </button>
            )}
          </>
        );
      }}
    </Load>
  );
}

export function Share({ workspace }: { workspace: Workspace }) {
  return (
    <Load read={() => workspace.api.places()}>
      {(places) =>
        places.length ? <Place workspace={workspace} places={places} /> : <p>No places</p>
      }
    </Load>
  );
}
function Place({ workspace, places }: { workspace: Workspace; places: Schema["SceneRead"][] }) {
  const [place, setPlace] = useState(places[0]?.id ?? "");
  const [issued, setIssued] = useState("");
  const [version, reload] = useState(0);
  const act = useAction();
  const { api, allowed } = workspace;
  return (
    <>
      <label>
        Place
        <select
          value={place}
          onChange={(e) => {
            setPlace(e.target.value);
            setIssued("");
          }}
        >
          {places.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      <Load key={place + ":" + String(version)} read={() => api.shares(place)}>
        {(shares) => (
          <>
            <Form
              submit={(data) => {
                const role = field(data, "role");
                if (role === "viewer" || role === "editor")
                  act({
                    run: () => api.share(place, field(data, "email"), role),
                    success: "Shared",
                    after: () => reload(version + 1),
                  });
              }}
            >
              <Email />
              <label>
                Role
                <select name="role">
                  <Roles roles={["viewer", "editor"]} />
                </select>
              </label>
              <button className={issued ? undefined : "tv-main"}>Share</button>
            </Form>
            {allowed.links && (
              <>
                <h2>View link</h2>
                {issued ? (
                  <button
                    className="tv-main"
                    onClick={() =>
                      act({
                        run: () => navigator.clipboard.writeText(issued),
                        success: "Copied",
                        after: () => setIssued(""),
                      })
                    }
                  >
                    Copy link
                  </button>
                ) : (
                  <Form
                    submit={(data) =>
                      act({
                        run: async () => {
                          const days = durations.find(
                            (n) =>
                              n <= (workspace.profile.organization.maxLinkDays ?? 90) &&
                              String(n) === field(data, "expires"),
                          );
                          if (!days) throw Error();
                          const result = await api.link(place, days);
                          setIssued(shareUrl(result.token));
                        },
                        after: () => reload(version + 1),
                      })
                    }
                  >
                    <label>
                      Expires
                      <select name="expires" defaultValue="7">
                        <Days max={workspace.profile.organization.maxLinkDays ?? 90} />
                      </select>
                    </label>
                    <button>Create link</button>
                  </Form>
                )}
              </>
            )}
            <h2>Shared with</h2>
            {!shares.length && <p>No shares</p>}
            {shares.map((row) => (
              <div className="tv-row" key={row.id}>
                <div>
                  {row.email ?? "View link"}
                  <div className="tv-muted">
                    {row.expiresAt ? date(row.expiresAt) : title(row.role)}
                  </div>
                </div>
                <button
                  aria-label={"Revoke " + (row.email ?? row.expiresAt ?? "link")}
                  onClick={() =>
                    act({
                      confirm: "Revoke access?",
                      label: "Revoke",
                      run: () => api.unshare(place, row.id),
                      after: () => {
                        setIssued("");
                        reload(version + 1);
                      },
                    })
                  }
                >
                  Revoke
                </button>
              </div>
            ))}
          </>
        )}
      </Load>
    </>
  );
}

const verbs = new Map(
  Object.entries({
    "invite.sent": "invited",
    "invite.accepted": "accepted an invitation to",
    "invite.revoked": "revoked an invitation for",
    "membership.joined": "joined",
    "membership.removed": "removed",
    "membership.role": "changed the role of",
    "organization.created": "created",
    "organization.deleted": "scheduled deletion of",
    "organization.restored": "restored",
    "organization.transferred": "transferred ownership to",
    "organization.updated": "updated",
    "link.opened": "opened link",
    "link.created": "created link",
    "link.shortened": "shortened link",
    "share.granted": "granted access",
    "share.revoked": "revoked access",
    "activity.exported": "exported activity for",
    "person.updated": "updated the profile of",
    "key.revoked": "revoked key",
  }),
);

async function events({ api, profile }: Workspace, query: string) {
  const rows = await api.activity(query);
  if (!rows.length) return [];
  const [members, invites] = await Promise.all([api.members(), api.invites()]);
  const org = profile.organization;
  const labels = new Map([[org.id, org.name]]);
  for (const person of members) labels.set(person.id, person.name || (person.email ?? person.id));
  for (const invite of invites) labels.set(invite.id, invite.email);
  return rows.map((row) => {
    const actor =
      row.actorName ??
      (row.actorId && row.actorKind === "person"
        ? (labels.get(row.actorId) ?? row.actorId)
        : [title(row.actorKind), row.actorId].filter(Boolean).join(" "));
    const target =
      (row.action === "membership.joined" && row.targetId === row.actorId) ||
      row.action === "invite.accepted"
        ? org.name
        : (row.targetName ?? (row.targetId && (labels.get(row.targetId) ?? row.targetId)));
    const verb = verbs.get(row.action) ?? "· " + row.action.replaceAll(".", " ");
    const summary = [actor, verb, target].filter(Boolean).join(" ");
    const detail = Object.entries(row.detail)
      .filter(([, value]) => value.trim())
      .map(([key, value]) => title(key) + " " + (key === "role" ? title(value) : value));
    if (row.ip) detail.push(row.ip);
    if (row.userAgent) detail.push(row.userAgent);
    return { id: row.id, summary, at: row.at, detail };
  });
}
export function Activity({ workspace }: { workspace: Workspace }) {
  const { api } = workspace;
  const [filter, setFilter] = useState("");
  const [before, page] = useState<number>();
  const act = useAction();
  const params = new URLSearchParams(filter);
  if (before !== undefined) params.set("before", String(before));
  return (
    <>
      <details>
        <summary>Filters</summary>
        <Form
          submit={(data) => {
            const query = new URLSearchParams();
            for (const key of ["action", "actor_id", "target_id", "since", "until"]) {
              const value = field(data, key);
              if (value)
                query.set(
                  key,
                  key === "since" || key === "until" ? new Date(value).toISOString() : value,
                );
            }
            page(undefined);
            setFilter(query.toString());
          }}
        >
          <label>
            Action
            <input name="action" />
          </label>
          <label>
            Actor ID
            <input name="actor_id" />
          </label>
          <label>
            Target ID
            <input name="target_id" />
          </label>
          <label>
            Since
            <input type="datetime-local" name="since" />
          </label>
          <label>
            Until
            <input type="datetime-local" name="until" />
          </label>
          <button>Apply</button>
        </Form>
      </details>
      <Load key={params.toString()} read={() => events(workspace, "?" + params.toString())}>
        {(rows) => (
          <>
            {!rows.length ? (
              <p>No activity</p>
            ) : (
              <>
                {rows.map((row) => {
                  const content = (
                    <div>
                      <span>{row.summary}</span>
                      <div className="tv-muted">{date(row.at)}</div>
                    </div>
                  );
                  return row.detail.length ? (
                    <details key={row.id}>
                      <summary>{content}</summary>
                      {row.detail.map((line, i) => (
                        <p key={i}>{line}</p>
                      ))}
                    </details>
                  ) : (
                    <div className="tv-row" key={row.id}>
                      {content}
                    </div>
                  );
                })}
                <button
                  className="tv-main"
                  onClick={() =>
                    act({
                      run: async () => {
                        const blob = await api.csv("?" + filter);
                        const a = document.createElement("a");
                        a.href = URL.createObjectURL(blob);
                        a.download = "activity.csv";
                        a.click();
                        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
                      },
                      after: () => page(before),
                    })
                  }
                >
                  Export CSV
                </button>
              </>
            )}
            {before !== undefined && <button onClick={() => page(undefined)}>Newest</button>}
            {rows.length === 100 && <button onClick={() => page(rows.at(-1)?.id)}>Older</button>}
          </>
        )}
      </Load>
    </>
  );
}
