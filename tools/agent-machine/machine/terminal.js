history.replaceState(null, "", "/");
const term = new window.Terminal({ scrollback: 5000 });
const fit = new window.FitAddon.FitAddon();
term.loadAddon(fit);
term.open(document.getElementById("terminal"));
const socket = new WebSocket("wss://" + location.host + "/shell");
socket.binaryType = "arraybuffer";
function resize() {
  fit.fit();
  socket.send(JSON.stringify([term.rows, term.cols]));
}
socket.onopen = () => {
  resize();
  window.addEventListener("resize", resize);
  const encoder = new TextEncoder();
  term.onData((data) => {
    if (socket.readyState === WebSocket.OPEN) socket.send(encoder.encode(data));
  });
  term.focus();
};
socket.onmessage = (event) => term.write(new Uint8Array(event.data));
socket.onclose = () => {
  window.removeEventListener("resize", resize);
  term.dispose();
};
