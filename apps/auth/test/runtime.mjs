// Test entry point only. No provider request leaves the loopback interface.
import { dispatch } from "../service.mjs";
import { start } from "../node.mjs";
export function fixture(config) {
  const network = globalThis.fetch.bind(globalThis);
  const idp = config.mock;
  globalThis.fetch = async (input, init) => {
    const url = new URL(input.url ?? input);
    if (url.origin === idp) return network(input, init);
    if (url.origin === "https://api.pwnedpasswords.com")
      return new Response(
        url.pathname === "/range/" + config.range.slice(0, 5)
          ? config.range.slice(5) + ":1"
          : "00000000000000000000000000000000000:0",
        { headers: { "Content-Type": "text/plain" } },
      );
    if (
      [
        "https://appleid.apple.com",
        "https://www.googleapis.com",
        "https://oauth2.googleapis.com",
      ].includes(url.origin)
    ) {
      const route = url.pathname.endsWith("/token")
        ? "/social/" + (url.hostname === "appleid.apple.com" ? "apple" : "google")
        : "/keys";
      return network(idp + route, init);
    }
    throw Error("No outbound requests in tests");
  };
  return (request, ip, defer) =>
    dispatch(
      request,
      request.headers.get("x-test-switches") === "hosted-only"
        ? { ...config, SSO: "false", SCIM: "false" }
        : config,
      {
        // Lets a flow visit from several networks on either runtime.
        ip: request.headers.get("x-test-network") ?? ip,
        defer,
        send: async (message) => {
          const r = await network(idp + "/mail", {
            method: "POST",
            body: JSON.stringify({ email: message.email, otp: message.otp ?? message.url }),
          });
          await r.text();
        },
      },
    );
}
export { start };
