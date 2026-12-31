import { X } from "lucide-react";
import { SignIn } from "@/scene/SignIn";
import "@/scene/scene.css";
import "@/scene/index.css";

/** Scanning takes an account here: visitors' scans are used up or switched off, or the place
 * belongs to someone who isn't signed in. The address keeps the place, also through Google. */
export default function SignInFirst({ back }: { back?: string | undefined }) {
  return (
    <div className="scene-browser">
      {back && (
        <a className="cap-close" href={back} aria-label="Close">
          <X />
        </a>
      )}
      <SignIn title="Sign in to scan" retry={() => location.reload()} />
    </div>
  );
}
