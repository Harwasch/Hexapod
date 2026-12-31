import { dispatch } from "../../apps/auth/service.mjs";
export function onRequest({ request, env }) {
  return dispatch(request, env);
}
