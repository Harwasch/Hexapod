import { useState } from "react";
import { CircleUser, LogOut, Trash2 } from "lucide-react";
import { customerSignIn, customerToken, deleteAccount, ownsFounder, signOut } from "./account";
import { Confirm } from "./Confirm";
import { usePopover } from "./usePopover";

/** Sign in, or for a signed-in customer sign out and delete the account. */
export function AccountMenu({ signIn, changed }: { signIn: () => void; changed: () => void }) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const [deleting, setDeleting] = useState(false);
  if (!customerSignIn) return null;
  if (!customerToken())
    return (
      <button className="account-sign-in" onClick={signIn}>
        Sign in
      </button>
    );
  return (
    <div ref={ref} className="place-menu account-menu">
      <button aria-label="Account" aria-expanded={open} onClick={() => setOpen(!open)}>
        <CircleUser />
      </button>
      {open && (
        <div className="place-options">
          <button onClick={() => void signOut().finally(changed)}>
            <LogOut />
            Sign out
          </button>
          {!ownsFounder() && (
            <button
              className="delete-place"
              onClick={() => {
                setOpen(false);
                setDeleting(true);
              }}
            >
              <Trash2 />
              Delete account
            </button>
          )}
        </div>
      )}
      {deleting && (
        <Confirm
          title="Delete your account and every place?"
          onConfirm={() => deleteAccount().then(changed)}
          onClose={() => setDeleting(false)}
        />
      )}
    </div>
  );
}
