import { createContext, useContext, type ReactNode } from "react";
export interface Action {
  run: () => Promise<unknown>;
  confirm?: string;
  label?: string;
  impact?: string[];
  signIn?: () => void;
  success?: string;
  after?: () => void;
  finish?: (done: () => void) => ReactNode;
}
export const Actions = createContext<(action: Action) => void>(() => {
  throw new Error("Missing action provider");
});
export const useAction = () => useContext(Actions);
export const date = (value: string) =>
  new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
export const title = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
export function field(data: FormData, name: string, trim = true) {
  const value = data.get(name);
  return typeof value === "string" ? (trim ? value.trim() : value) : "";
}
