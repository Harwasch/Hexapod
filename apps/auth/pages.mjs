import { dispatch } from "./service.mjs";
export function onRequest({ request, env, waitUntil }) {
  return dispatch(request, env, {
    // This is the function the browser reaches. Cloudflare sets the address itself.
    ip: request.headers.get("cf-connecting-ip"),
    defer: (task) => waitUntil(new Promise((resolve) => setTimeout(resolve, 0)).then(task)),
  });
}
