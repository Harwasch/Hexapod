import { dispatch } from "./service.mjs";
export function onRequest({ request, env, waitUntil }) {
  return dispatch(request, env, {
    defer: (task) => waitUntil(new Promise((resolve) => setTimeout(resolve, 0)).then(task)),
  });
}
