import { signOut } from "../scene/account";
import { Page } from "./Controls";
import { SecurityPage } from "./Optional";
import type { Security } from "./services";
import type { Schema } from "./access";
import { useAction } from "./actions";

function Leave({ close }: { close: () => void }) {
  const act = useAction();
  return <button onClick={() => act({ run: signOut, after: close })}>Sign out</button>;
}
export function Recovery({
  profile,
  service,
  close,
}: {
  profile: Schema["MyProfile"];
  service: Security;
  close: () => void;
}) {
  const allowed = { write: !profile.organization.suspended, configure: false, company: false };
  function exit() {
    const url = new URL(location.href);
    url.searchParams.delete("connect");
    history.replaceState(history.state, "", url);
    close();
  }
  return (
    <Page heading="Security" close={exit}>
      {(revision) => (
        <>
          <SecurityPage key={revision} workspace={{ profile, allowed }} service={service} />
          <Leave close={exit} />
        </>
      )}
    </Page>
  );
}
