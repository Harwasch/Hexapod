import { SignIn } from "@/scene/SignIn";
import "@/scene/scene.css";
import "@/scene/index.css";

/** Visitors' scans are used up for today, or switched off: an account has its own. */
export default function SignInFirst() {
  return (
    <div className="scene-browser">
      <SignIn title="Sign in to scan" retry={() => location.replace("/scan")} />
    </div>
  );
}
