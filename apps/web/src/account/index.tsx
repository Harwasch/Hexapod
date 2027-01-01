import { choose, selected, resumeSelection } from "./selection";
import { useEffect, useRef, useState, useSyncExternalStore, type ComponentProps } from "react";
import {
  Building2,
  ChevronRight,
  CircleUser,
  History,
  LockKeyhole,
  LogOut,
  Share2,
  ShieldCheck,
  Users,
  Wallet,
} from "lucide-react";
import { AccountMenu } from "../scene/AccountMenu";
import {
  accountEmail,
  customerSignIn,
  customerToken,
  onAccountChange,
  signOut,
} from "../scene/account";
import { forgetCards } from "../scene/cardCache";
import { forgetPrefetched } from "../scene/prefetch";
import { access } from "./access";
import { useAction } from "./actions";
import { client, shared } from "./api";
import { Load, Page, State } from "./Controls";
import { Account, Activity, Organizations, Share, Team, type Workspace } from "./Organization";
import { current, discard, enabled, subscribe } from "./runtime";
import { DeleteAccount } from "./DeleteAccount";
import { checkPolicy, dismissPolicy, requiredSignIn, hosted, security } from "./hosted";
import { Recovery } from "./Recovery";
import { Gate } from "./Gate";
import { Optional } from "./Optional";
import "./tokens.css";
import "./account.css";

type Props = ComponentProps<typeof AccountMenu>;
export function AccountEntry(props: Props) {
  return enabled().organizations ? <Entry {...props} /> : <AccountMenu {...props} />;
}

const icons = {
  Account: CircleUser,
  Security: LockKeyhole,
  Team: Users,
  Privacy: ShieldCheck,
  Plan: Wallet,
  Activity: History,
  "Share place": Share2,
  "Choose organization": Building2,
};
type Screen = keyof typeof icons;
type View = Awaited<ReturnType<typeof shared>>;
function Thumbnail({ blob, name }: { blob: Blob; name: string }) {
  const ref = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const url = URL.createObjectURL(blob);
    if (ref.current) ref.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [blob]);
  return <img ref={ref} alt={name} />;
}
function Preview({ view }: { view: View }) {
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const timer = setInterval(() => {
      if (Date.parse(view.expiresAt) <= Date.now()) setExpired(true);
    }, 1000);
    return () => clearInterval(timer);
  }, [view]);
  if (expired) return <State state="Expired" />;
  return (
    <Load
      read={async () => {
        const scene = await view.scene();
        const blob =
          scene.thumbnailVersion == null ? null : await view.thumbnail(scene.thumbnailVersion);
        return { name: scene.name, blob };
      }}
    >
      {({ name, blob }) => (
        <>
          <h2>{name}</h2>
          {blob ? <Thumbnail blob={blob} name={name} /> : <p>No preview</p>}
        </>
      )}
    </Load>
  );
}
function Landing({
  receipt,
  session,
  signIn,
  select,
}: {
  receipt: NonNullable<ReturnType<typeof current>>;
  session: string;
  signIn: () => void;
  select: Workspace["select"];
}) {
  const [view, setView] = useState<View>();
  const invite = receipt.kind === "invite";
  return (
    <Page heading={invite ? "Accept invite" : "Shared place"} close={discard}>
      {() =>
        view ? (
          <Preview view={view} />
        ) : (
          <Receipt
            invite={invite}
            token={receipt.token}
            session={session}
            signIn={signIn}
            select={select}
            setView={setView}
          />
        )
      }
    </Page>
  );
}
function Receipt({
  setView,
  invite,
  token,
  session,
  signIn,
  select,
}: {
  setView: (view: View) => void;
  invite: boolean;
  token: string;
  session: string;
  signIn: () => void;
  select: Workspace["select"];
}) {
  const act = useAction();
  if (!token) return <State state="Unavailable" />;
  if (!invite)
    return (
      <button
        className="tv-main"
        onClick={() =>
          act({ run: async () => setView(await shared(token)), after: () => undefined })
        }
      >
        Open place
      </button>
    );
  if (!session)
    return (
      <button className="tv-main" onClick={signIn}>
        Sign in
      </button>
    );
  return (
    <>
      <p>{accountEmail()}</p>
      <button
        className="tv-main"
        onClick={() => act({ run: async () => select((await client(session).accept(token)).id) })}
      >
        Accept
      </button>
    </>
  );
}

// Resolve an invite or isolated view before the scene router starts any requests.
export function AccountRoot({
  children,
  changed,
}: {
  children: React.ReactNode;
  changed: () => void;
}) {
  if (!enabled().organizations) return children;
  if (import.meta.env.VITE_ORGANIZATIONS === "true")
    return (
      <>
        <Membership changed={changed} />
        <Boundary changed={changed}>{children}</Boundary>
      </>
    );
  return <Boundary changed={changed}>{children}</Boundary>;
}
function Membership({ changed }: Pick<Props, "changed">) {
  const session = useSyncExternalStore(onAccountChange, customerToken);
  useEffect(() => {
    if (!session) return;
    function ended() {
      forgetPrefetched();
      void forgetCards();
      if (location.hash) location.hash = "";
      changed();
    }
    const check = () => {
      if (selected() && !document.hidden) void resumeSelection(session).catch(() => undefined);
    };
    window.addEventListener("organization-ended", ended);
    window.addEventListener("focus", check);
    return () => {
      window.removeEventListener("organization-ended", ended);
      window.removeEventListener("focus", check);
    };
  }, [session, changed]);
  return null;
}

function Boundary({ children, changed }: { children: React.ReactNode; changed: () => void }) {
  const session = useSyncExternalStore(onAccountChange, customerToken);
  const receipt = useSyncExternalStore(subscribe, current);
  const [signing, start] = useState<number>();
  const [skipChallenge, skip] = useState(false);
  const recovery = session && requiredSignIn();
  const content = recovery ? (
    <Recovery
      profile={recovery}
      service={security}
      close={() => {
        dismissPolicy();
        changed();
      }}
    />
  ) : receipt && (receipt.kind !== "invite" || session || signing !== receipt.id) ? (
    <Session session={session} signIn={() => start(receipt.id)} changed={changed} />
  ) : (
    children
  );
  if (!session && skipChallenge) return content;
  return (
    <Gate signedIn={!!session} changed={changed} signIn={() => skip(true)}>
      {content}
    </Gate>
  );
}

function Entry(props: Props) {
  const session = useSyncExternalStore(onAccountChange, customerToken);
  // Hosted refresh already checked the person. Preserve an active two-step setup only.
  const [owner, setOwner] = useState({ session, version: 0, renewal: 0 });
  if (owner.session !== session) {
    const same = hosted && session && owner.session;
    setOwner({
      session,
      version: same ? owner.version : owner.version + 1,
      renewal: owner.renewal + 1,
    });
  }
  return (
    <Gate key={owner.version} signedIn={!!session} {...props}>
      <Session {...props} session={session} renewal={owner.renewal} />
    </Gate>
  );
}
function Logout({ changed }: Pick<Props, "changed">) {
  const act = useAction();
  return (
    <button
      className="tv-logout"
      onClick={() =>
        act(
          // Signing out unmounts this menu. The places view still needs to refresh.
          import.meta.env.VITE_ORGANIZATIONS === "true"
            ? { run: () => signOut().then(changed) }
            : { run: signOut, after: changed },
        )
      }
    >
      <LogOut aria-hidden />
      Sign out
    </button>
  );
}
function Session({
  session,
  renewal = 0,
  ...props
}: Props & { session: string; renewal?: number }) {
  const receipt = useSyncExternalStore(subscribe, current);
  const flags = enabled();
  const [screen, go] = useState<Screen | undefined>(() =>
    session && flags.privacy && new URLSearchParams(location.search).get("account") === "privacy"
      ? "Privacy"
      : undefined,
  );
  const tenant = useRef<string>(undefined);
  function signInAgain() {
    go(undefined);
    void Promise.resolve(signOut()).then(props.signIn, props.changed);
  }
  async function select(id?: string) {
    if (import.meta.env.VITE_ORGANIZATIONS === "true") {
      const profile = id ? await client(session, id).profile() : undefined;
      if (profile) checkPolicy(profile);
      choose(profile);
    } else if (id) checkPolicy(await client(session, id).profile());
    tenant.current = id;
    forgetPrefetched();
    await forgetCards();
    discard();
    go(undefined);
    props.changed();
  }
  if (receipt)
    return (
      <Landing
        key={receipt.id}
        receipt={receipt}
        session={session}
        signIn={props.signIn}
        select={select}
      />
    );
  if (!customerSignIn) return null;
  if (!session)
    return (
      <button className="account-sign-in" onClick={props.signIn}>
        Sign in
      </button>
    );
  return (
    <>
      <button
        className="tv-account tv-avatar"
        aria-label="Account"
        aria-haspopup="dialog"
        onClick={() => go("Account")}
      >
        <CircleUser aria-hidden />
      </button>
      {screen && (
        <Page
          key={screen === "Security" ? screen : screen + String(renewal)}
          settings
          heading={screen}
          close={() => go(undefined)}
          back={screen === "Account" ? undefined : () => go("Account")}
        >
          {(revision) => (
            <Load
              key={revision}
              read={async () => {
                const profile = await client(session, tenant.current).profile();
                tenant.current ??= profile.organization.id;
                const api = client(session, profile.organization.id);
                const limits = await api.limits();
                return { profile, api, limits, allowed: access(profile.organization, limits) };
              }}
            >
              {(data) => {
                const { allowed } = data;
                const workspace = { ...data, select };
                const pages: Record<Screen, boolean> = {
                  Account: true,
                  Team: allowed.team,
                  Security: flags.security,
                  Privacy: flags.privacy,
                  Activity: allowed.activity,
                  Plan: flags.plan && allowed.plan,
                  "Share place": allowed.share,
                  "Choose organization": true,
                };
                const nav = (Object.keys(icons) as Screen[]).filter(
                  (key) => pages[key] && key !== "Choose organization",
                );
                return (
                  <>
                    <div className="tv-panel">
                      {!pages[screen] ? (
                        <State state="Unavailable" />
                      ) : screen === "Account" ? (
                        <>
                          <Account workspace={workspace} choose={() => go("Choose organization")} />
                          {(import.meta.env.VITE_ORGANIZATIONS === "true" || flags.security) &&
                            !flags.privacy && (
                              <DeleteAccount workspace={workspace} signIn={signInAgain} />
                            )}
                        </>
                      ) : screen === "Team" ? (
                        <Team workspace={workspace} signIn={signInAgain} />
                      ) : screen === "Choose organization" ? (
                        <Organizations workspace={workspace} />
                      ) : screen === "Share place" ? (
                        <Share workspace={workspace} />
                      ) : screen === "Activity" ? (
                        <Activity workspace={workspace} />
                      ) : (
                        <Optional
                          {...{
                            screen,
                            workspace,
                            limits: data.limits,
                            changed: props.changed,
                            signIn: signInAgain,
                          }}
                        />
                      )}
                    </div>
                    <nav aria-label="Settings">
                      {nav.map((key) => {
                        const Icon = icons[key];
                        return (
                          <button
                            key={key}
                            aria-current={screen === key ? "page" : undefined}
                            onClick={() => go(key)}
                          >
                            <Icon aria-hidden />
                            {key}
                            <ChevronRight aria-hidden className="tv-next" />
                          </button>
                        );
                      })}
                    </nav>
                    {screen === "Account" && <Logout changed={props.changed} />}
                  </>
                );
              }}
            </Load>
          )}
        </Page>
      )}
    </>
  );
}
