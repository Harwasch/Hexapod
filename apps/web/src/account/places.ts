import { useEffect, useState, useSyncExternalStore } from "react";
import { customerToken, onAccountChange } from "../scene/account";
import { client } from "./api";

function session() {
  return import.meta.env.VITE_ORGANIZATIONS === "true" ? customerToken() : "";
}
function subscribe(listener: () => void) {
  return import.meta.env.VITE_ORGANIZATIONS === "true"
    ? onAccountChange(listener)
    : () => undefined;
}

// The organization list excludes one-place grants. Editing a shared place never includes trash.
export async function placeAccess(token: string, place?: string) {
  if (import.meta.env.VITE_ORGANIZATIONS !== "true" || !token) return true;
  const { organization: org } = await client(token).profile();
  if (org.suspended || org.readOnly || !["owner", "admin", "editor"].includes(org.role))
    return false;
  return !place || (await client(token, org.id).places()).some((row) => row.id === place);
}

export function usePlaceAccess(place?: string) {
  const token = useSyncExternalStore(subscribe, session);
  const [grant, set] = useState<{ token: string; place: string | undefined }>();
  useEffect(() => {
    if (!token) return;
    let current = true;
    void placeAccess(token, place)
      .then((allowed) => {
        if (current && allowed) set({ token, place });
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [token, place]);
  return { catalog: !token, edit: !token || (grant?.token === token && grant.place === place) };
}
