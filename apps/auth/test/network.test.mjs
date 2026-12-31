import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, Socket } from "node:net";
import { once } from "node:events";

test("the suite only opens loopback sockets", async () => {
  assert.equal(Socket.prototype.connect.name, "loopbackConnect");
  for (const host of ["example.com", "192.0.2.1", "2001:db8::1"]) {
    assert.throws(() => new Socket().connect({ host, port: 443 }), /outside network/);
  }
  const server = createServer((client) => client.end());
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const socket = new Socket().connect(server.address().port, "127.0.0.1");
    await once(socket, "connect");
    socket.destroy();
  } finally {
    server.close();
  }
});
