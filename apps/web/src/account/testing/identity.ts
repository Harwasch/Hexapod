// Only the file review build redirects scene imports here. No real session or storage.
let signedIn = false;
const listeners = new Set<() => void>();
export function identify(value: boolean) {
  signedIn = value;
  listeners.forEach((listener) => listener());
}
export const customerSignIn = true;
export const customerToken = () => (signedIn ? "preview" : "");
export const accountEmail = () => "sky@example.com";
export const accountReady = () => undefined;
export const ownsFounder = () => false;
export const signOut = () => {
  identify(false);
  return Promise.resolve();
};
export const onAccountChange = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
export const forgetCards = () => Promise.resolve();
export const forgetPrefetched = () => undefined;
export const AccountMenu = () => null;
