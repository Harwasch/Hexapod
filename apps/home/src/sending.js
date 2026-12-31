/** The video cut where the server said to, each piece beside the address it goes to. */
export const parts = (blob, { size, urls }) =>
  urls.map((url, i) => ({ url, body: blob.slice(i * size, (i + 1) * size) }));

const put = (url, body, moved) =>
  new Promise((ok, no) => {
    const x = new XMLHttpRequest(); // fetch can't say how much of a body has gone
    x.open("PUT", url);
    x.upload.onprogress = (e) => moved(e.loaded);
    x.onload = () => {
      const etag = x.getResponseHeader("ETag");
      if (x.status === 200 && etag) ok(etag);
      else no(new Error(`part: ${x.status}`));
    };
    x.onerror = x.ontimeout = () => no(new Error("part: no connection"));
    x.timeout = 300000;
    x.send(body);
  });

/** Sends the parts two at a time, each tried up to four times. `far(0..1)` hears how far along. */
export async function send(all, far, { sender = put, rest = 1500 } = {}) {
  const total = all.reduce((n, p) => n + p.body.size, 0);
  const moved = all.map(() => 0);
  const etags = [];
  const say = () => far(moved.reduce((a, b) => a + b, 0) / total);
  let next = 0;
  let dead = false;
  const run = async () => {
    while (next < all.length && !dead) {
      const i = next++;
      for (let tries = 1; ; tries++) {
        try {
          etags[i] = await sender(all[i].url, all[i].body, (n) => {
            moved[i] = Math.min(n, all[i].body.size);
            say();
          });
          moved[i] = all[i].body.size;
          say();
          break;
        } catch (e) {
          moved[i] = 0;
          if (tries === 4 || dead) {
            dead = true;
            throw e;
          }
          await new Promise((ok) => setTimeout(ok, rest * tries));
        }
      }
    }
  };
  await Promise.all([run(), run()]);
  return etags;
}
