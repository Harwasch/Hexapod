export function makeSender(env) {
  if (
    env.AUTH_MAIL === "console" &&
    ["localhost", "127.0.0.1"].includes(new URL(env.AUTH_ORIGIN).hostname)
  ) {
    return async () => {
      console.info("Teloverse mail queued");
    };
  }
  const endpoint = new URL(env.AUTH_MAIL_URL);
  if (
    endpoint.protocol !== "https:" ||
    endpoint.username ||
    endpoint.password ||
    !env.AUTH_MAIL_SECRET
  )
    throw Error("Mail configuration required");
  return async (message) => {
    const r = await fetch(endpoint, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: "Bearer " + env.AUTH_MAIL_SECRET,
      },
      body: JSON.stringify(message),
      redirect: "error",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw Error("Delivery unavailable");
  };
}
