// Cover both node:http and undici, including redirects. Keep local database
// and test servers available. The default host of net.connect is localhost.
import { Socket } from "node:net";

const connect = Socket.prototype.connect;
Socket.prototype.connect = function loopbackConnect(...args) {
  const first = Array.isArray(args[0]) ? args[0] : args;
  const options = first[0];
  const host =
    typeof options === "object"
      ? (options.host ?? options.hostname)
      : typeof first[1] === "string"
        ? first[1]
        : undefined;
  if (host !== undefined && !["localhost", "127.0.0.1", "::1"].includes(host))
    throw Error("Test attempted outside network");
  return Reflect.apply(connect, this, args);
};
