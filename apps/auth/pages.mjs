import { dispatch } from "./service.mjs";
export function onRequest({ request, env }) {
  return dispatch(request, env);
}
