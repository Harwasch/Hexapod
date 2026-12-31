import { createRoot } from "react-dom/client";
import { SignIn } from "../scene/SignIn";

export function verifyAgain() {
  return new Promise<void>((resolve, reject) => {
    const dialog = document.createElement("dialog");
    dialog.className = "tv-account tv-confirm";
    document.body.append(dialog);
    const root = createRoot(dialog);
    function close(ok: boolean) {
      dialog.close();
      root.unmount();
      dialog.remove();
      if (ok) resolve();
      else reject(Error());
    }
    dialog.oncancel = () => close(false);
    root.render(
      <div className="scene-browser">
        <SignIn
          title="Sign in again"
          before={async () => {
            throw Error();
          }}
          retry={() => close(true)}
        />
        <button onClick={() => close(false)}>Cancel</button>
      </div>,
    );
    dialog.showModal();
  });
}
