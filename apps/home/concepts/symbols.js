const marks = {
  phone: `<rect x="10" y="3" width="28" height="42" rx="6.5"/>
   <circle cx="17" cy="10" r="2.5"/><circle cx="24.5" cy="10" r="2.5"/>
   <path d="M20 39.5h8"/>`,
  drone: `<rect x="20" y="16" width="8" height="16" rx="3.5"/>
   <path d="M10 10l10 10m8 0 10-10M10 38l10-10m8 0 10 10"/>
   <circle cx="10" cy="10" r="7.25"/><circle cx="38" cy="10" r="7.25"/>
   <circle cx="10" cy="38" r="7.25"/><circle cx="38" cy="38" r="7.25"/>`,
  cube: `<path d="M24 3 43 13.5v21L24 45 5 34.5v-21zM5 13.5 24 24l19-10.5M24 24v21"/>`,
};
for (const node of document.querySelectorAll("[data-icon]")) {
  node.innerHTML = `<svg aria-hidden="true" viewBox="0 0 48 48">${marks[node.dataset.icon]}</svg>`;
}
if (!document.querySelector("canvas")) document.body.dataset.ready = "true";
