// Loaded ahead of the independently bundled page transports only when enabled.
(() => {
  const api = document.currentScript.dataset.api || location.origin;
  const send = window.fetch.bind(window);
  function show() {
    if (document.getElementById("availability")) return;
    const dialog = document.createElement("dialog");
    dialog.id = "availability";
    dialog.setAttribute("aria-labelledby", "availability-title");
    dialog.style.cssText =
      "border:0;padding:32px;background:#101112;color:white;text-align:center;font:18px 'Instrument Sans',sans-serif;width:min(100vw,480px);box-sizing:border-box";
    const title = document.createElement("h1");
    title.id = "availability-title";
    title.style.fontSize = "24px";
    title.textContent = "Temporarily unavailable";
    const close = document.createElement("button");
    close.textContent = "Close";
    close.style.cssText =
      "min-height:44px;min-width:100px;border:0;background:white;color:black;border-radius:24px;font:inherit";
    close.onclick = () => {
      dialog.close();
      dialog.remove();
    };
    dialog.onclose = () => dialog.remove();
    dialog.append(title, close);
    document.body.append(dialog);
    dialog.showModal();
  }
  window.fetch = async (...args) => {
    const response = await send(...args);
    if (
      response.status === 503 &&
      response.url.startsWith(api + "/api/v1/") &&
      response.headers.get("content-type")?.includes("application/json")
    ) {
      const problem = await response
        .clone()
        .json()
        .catch(() => null);
      if (problem?.code === "database_unavailable") show();
    }
    return response;
  };
})();
