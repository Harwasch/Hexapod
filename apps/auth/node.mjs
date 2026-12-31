import { createServer } from "node:http";
import { pathToFileURL } from "node:url";
import { dispatch } from "./service.mjs";
import { visitor } from "./visitor.mjs";
export function start(env, serve = (req, ip, defer) => dispatch(req, env, { ip, defer })) {
  return createServer(async (req, res) => {
    try {
      const request = new Request(env.AUTH_ORIGIN + req.url, {
        method: req.method,
        headers: req.headers,
        body: ["GET", "HEAD"].includes(req.method) ? undefined : req,
        duplex: "half",
      });
      const r = await serve(
        request,
        visitor(request.headers, env, req.socket.remoteAddress),
        (task) => res.once("finish", task),
      );
      res.writeHead(r.status, {
        ...Object.fromEntries(r.headers),
        "set-cookie": r.headers.getSetCookie(),
      });
      res.end(Buffer.from(await r.arrayBuffer()));
    } catch {
      res.writeHead(500);
      res.end();
    }
  }).listen(Number(process.env.PORT ?? 3000), process.env.AUTH_BIND ?? "127.0.0.1");
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) start(process.env);
