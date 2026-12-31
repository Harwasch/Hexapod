import type { components } from "@twin/contracts";
import { hostedSignIn } from "@/account/signIn";

type Schema = components["schemas"];
export type Customer = Schema["StaffCustomer"];
export type Summary = Schema["StaffSummary"];
export type Person = Schema["StaffPerson"];
export type Session = Schema["StaffSession"] & { bearer: string };
export type Screen =
  | { view: "find"; rows: Summary[]; query: string; offset: number }
  | { view: "customer"; customer: Customer }
  | { view: "visit"; place: Schema["StaffPlace"]; organizationId: string }
  | { view: "reports"; rows: Schema["ReportRead"][]; offset: number }
  | { view: "requests"; rows: Schema["StaffRequest"][]; offset: number }
  | { view: "directory"; rows: Person[] }
  | { view: "done"; organizationId?: string }
  | { view: "home" };
export type Action =
  | "find"
  | "customer"
  | "visit"
  | "reports"
  | "requests"
  | "directory"
  | "assign"
  | "retire"
  | "role"
  | "credit"
  | "refund"
  | "resend"
  | "suspend"
  | "restore";
export interface Command {
  action: Action;
  label: string;
  target?: string;
  payments?: Customer["payments"];
  data?: Record<string, string | number>;
}

export function paymentAmount(input: string, payment: NonNullable<Customer["payments"]>[number]) {
  const { decimals, available } = payment;
  if (!/^\d{1,8}(?:\.\d+)?$/.test(input) || ![0, 2, 3].includes(decimals))
    throw Error("Invalid amount");
  const [whole, fraction = ""] = input.split(".");
  if (fraction.length > decimals) throw Error("Invalid amount");
  const amount = Number(String(whole) + fraction.padEnd(decimals, "0"));
  if (!Number.isSafeInteger(amount) || amount < 1 || amount > available || amount > 99_999_999)
    throw Error("Invalid amount");
  return amount;
}

export class Denied extends Error {}
async function post<T>(bearer: string, action: Action | "session", body: object): Promise<T> {
  const url = (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/staff/" + action;
  const response = await fetch(url, {
    method: "POST",
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + bearer },
    body: JSON.stringify(body),
  });
  if (response.status === 401 || response.status === 403) throw new Denied();
  if (!response.ok)
    throw new Error(
      response.status === 404
        ? "Unavailable"
        : response.status === 409
          ? "Action refused"
          : "Request failed",
    );
  return (await response.json()) as T;
}

export function login(reason: string, enter: (session: Session) => void) {
  return hostedSignIn(
    {
      person: "",
      org: "",
      async restore(bearer) {
        const session = await post<Schema["StaffSession"]>(bearer, "session", { reason });
        enter({ ...session, bearer });
        return session.personId;
      },
      reauthenticate() {
        return Promise.reject(new Denied());
      },
    },
    true,
  );
}

export async function run(session: Session, command: Command, form: FormData): Promise<Screen> {
  const { action, data } = command;
  const body = { ...data, ...Object.fromEntries(form) };
  if (action === "role" && !body.role) Object.assign(body, { role: null });
  if (action === "credit" || action === "refund") {
    const payment = command.payments?.find((p) => p.reference === body.reference);
    if (!payment || typeof body.amount !== "string") throw Error("Invalid payment");
    Object.assign(body, { amount: paymentAmount(body.amount, payment) });
  }
  const offset = Number(data?.offset ?? 0);
  const request = <T>() => post<T>(session.bearer, action, body);
  switch (action) {
    case "find":
      return { view: action, rows: await request(), query: String(data?.query), offset };
    case "reports":
      return { view: action, rows: await request(), offset };
    case "requests":
      return { view: action, rows: await request(), offset };
    case "directory":
      return { view: action, rows: await request() };
    case "customer":
      return { view: action, customer: await request() };
    case "visit":
      return { view: action, place: await request(), organizationId: String(data?.organizationId) };
    default:
      await request();
      return typeof data?.organizationId === "string"
        ? { view: "done", organizationId: data.organizationId }
        : { view: "done" };
  }
}
