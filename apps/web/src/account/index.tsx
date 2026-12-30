import { useEffect, useState, useSyncExternalStore, type ComponentProps } from "react";
import {
  Building2,
  CircleUser,
  History,
  LockKeyhole,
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
function Preview({ view }: { view: View }) {
  const [url, setUrl] = useState("");
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const timer = setInterval(() => {
      if (Date.parse(view.expiresAt) <= Date.now()) setExpired(true);
    }, 1000);
    return () => clearInterval(timer);
  }, [view]);
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  if (expired) return <State state="Expired" />;
  return (
    <Load
      read={async () => {
        const scene = await view.scene();
        if (scene.thumbnailVersion != null) {
          const blob = await view.thumbnail(scene.thumbnailVersion);
          setUrl(URL.createObjectURL(blob));
        }
        return scene;
      }}
    >
      {(scene) => (
        <>
          <h2>{scene.name}</h2>
          {url ? <img alt={scene.name} src={url} /> : <p>No preview</p>}
        </>
      )}
    </Load>
  );
}
function Receipt({
  invite,
  token,
  session,
  signIn,
  select,
}: {
  invite: boolean;
  token: string;
  session: string;
  signIn: () => void;
  select: Workspace["select"];
}) {
  const [view, setView] = useState<View>();
  const act = useAction();
  if (!token) return <State state="Unavailable" />;
  if (view) return <Preview view={view} />;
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

function Entry(props: Props) {
  const session = useSyncExternalStore(onAccountChange, customerToken);
  return (
    <Gate signedIn={!!session} {...props}>
      <Session {...props} session={session} />
    </Gate>
  );
}
function Session({ session, ...props }: Props & { session: string }) {
  const receipt = useSyncExternalStore(subscribe, current);
  const flags = enabled();
  const [screen, go] = useState<Screen>();
  async function select(id?: string) {
    if (id) await client(session, id).profile();
    forgetPrefetched();
    await forgetCards();
    discard();
    go(undefined);
    props.changed();
  }
  if (receipt) {
    const invite = receipt.kind === "invite";
    return (
      <Page heading={invite ? "Accept invite" : "Shared place"} close={discard}>
        {() => (
          <Receipt
            invite={invite}
            token={receipt.token}
            session={session}
            signIn={props.signIn}
            select={select}
          />
        )}
      </Page>
    );
  }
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
          key={screen}
          heading={screen}
          close={() => go(undefined)}
          back={screen === "Account" ? undefined : () => go("Account")}
        >
          {(revision) => (
            <Load
              key={revision}
              read={async () => {
                const profile = await client(session).profile();
                const api = client(session, profile.organization.id);
                const limits = await api.limits();
                return { profile, api, limits, allowed: access(profile.organization, limits) };
              }}
            >
              {(data) => {
                const { api, allowed } = data;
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
                          </button>
                        );
                      })}
                    </nav>
                    <div className="tv-panel">
                      {!pages[screen] ? (
                        <State state="Unavailable" />
                      ) : screen === "Account" ? (
                        <Account
                          workspace={workspace}
                          choose={() => go("Choose organization")}
                          logout={async () => {
                            await signOut();
                            props.changed();
                          }}
                        />
                      ) : screen === "Team" ? (
                        <Team workspace={workspace} />
                      ) : screen === "Choose organization" ? (
                        <Organizations workspace={workspace} />
                      ) : screen === "Share place" ? (
                        <Share workspace={workspace} />
                      ) : screen === "Activity" ? (
                        <Activity api={api} />
                      ) : (
                        <Optional
                          {...{ screen, workspace, limits: data.limits, changed: props.changed }}
                        />
                      )}
                    </div>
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
