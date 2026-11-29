const paths = {
  book: '<path d="M3 4c4 0 6 .7 9 3 3-2.3 5-3 9-3v15c-4 0-6 .7-9 3-3-2.3-5-3-9-3zM12 7v15"/>',
  upload: '<path d="M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4"/>',
  camera: '<path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/>',
  file: '<path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6"/>',
  image:
    '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8" cy="8" r="1.4"/><path d="m4 18 5-5 3 3 4-6 5 8"/>',
  headphones:
    '<path d="M3 14v-2a9 9 0 0 1 18 0v2"/><rect x="3" y="12" width="4" height="8" rx="2"/><rect x="17" y="12" width="4" height="8" rx="2"/>',
  volume:
    '<path d="M3 9h4l5-5v16l-5-5H3zM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14"/>',
  play: '<path d="m7 4 12 8-12 8z"/>',
  pause: '<path d="M8 4v16m8-16v16"/>',
  stop: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
  chat: '<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H5l-3 2 1.5-6A8.5 8.5 0 1 1 21 11.5Z"/><path d="M7.5 10h9m-9 4h6"/>',
  mic: '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0m-7 7v4m-4 0h8"/>',
  save: '<path d="M4 3h13l4 4v14H3V3zM7 3v6h9V3M7 21v-8h10v8"/>',
  edit: '<path d="m14 5 5 5m-14 9 5-1L21 7l-4-4L5 15z"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="2.5"/>',
  "eye-off":
    '<path d="m3 3 18 18M3 10s4-6 9-6m4 2c3 1 6 6 6 6s-1 2-3 4M3 12s4 7 9 7c2 0 3 0 4-1"/>',
  "chevron-left": '<path d="m14.5 5-7 7 7 7"/>',
  "chevron-right": '<path d="m9.5 5 7 7-7 7"/>',
  x: '<path d="m6 6 12 12m0-12L6 18"/>',
  check: '<path d="m3 12 6 6L21 6"/>',
  sliders:
    '<path d="M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11"/><circle cx="10" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
  crop: '<path d="M6 2v16h16M2 6h16v16"/>',
  refresh: '<path d="M20 10a8 8 0 1 0-1 8M20 4v6h-6"/>',
  loader: '<path d="M21 12a9 9 0 1 1-9-9"/>',
  alert: '<path d="M12 3 2 21h20zM12 9v5m0 3v.2"/>',
  expand: '<path d="M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  plus: '<path d="M12 4v16M4 12h16"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  access:
    '<circle cx="12" cy="4.5" r="2"/><path d="m4 8 8 2 8-2m-8 2v4m0 0-5 7m5-7 5 7"/>',
  layers: '<path d="m2 8 10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  audio: '<path d="M3 10v4m4-8v12m5-16v20m5-16v12m4-8v4"/>',
  atom: '<ellipse cx="12" cy="12" rx="10" ry="4" transform="rotate(45 12 12)"/><ellipse cx="12" cy="12" rx="10" ry="4" transform="rotate(-45 12 12)"/><circle cx="12" cy="12" r="1"/>',
  math: '<path d="M3 20h18M5 21V3m2 3c3 12 8 12 13 0"/>',
  logout: '<path d="M10 3H4v18h6m-1-9h12m-5-5 5 5-5 5"/>',
  folder: '<path d="M2 6h7l2 3h11v11H2z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 3"/>',
  search: '<circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/>',
  board: '<path d="M3 4h18v13H3zM12 17v4m-5 1 5-4 5 4M6 12l3-3 3 2 5-4"/>',
  pen: '<path d="M4 3h15v18H4zM7 3v18m3-13h6m-6 4h6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.1"/>',
  enter: '<path d="M14 3h6v18h-6m-3-14 5 5-5 5m5-5H3"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v5m10-5v5M3 11h18"/>',
  contrast:
    '<circle cx="12" cy="12" r="9"/><path fill="currentColor" d="M12 3a9 9 0 0 1 0 18z"/>',
};
export const icon = (name, size = 20) =>
  `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.file}</svg>`;
export const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (char) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        char
      ],
  );
export async function api(path, options = {}) {
  const res = await fetch(path, {
    method: options.method || "GET",
    credentials: "same-origin",
    signal: options.signal,
    headers: options.body ? { "Content-Type": "application/json" } : {},
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = new Error(data.error || "Η ενέργεια απέτυχε. Δοκίμασε ξανά.");
    e.status = res.status;
    throw e;
  }
  return data;
}
export function notify(message) {
  const el = document.querySelector("#toast");
  el.textContent = message;
  el.classList.add("visible");
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => el.classList.remove("visible"), 4500);
}
export function dateLabel(date) {
  return new Intl.DateTimeFormat("el-GR", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(new Date(date + "T12:00:00"));
}
export function modal(title, body, setup) {
  const d = document.querySelector("#modal");
  if (d.open) d.close();
  d.innerHTML = `<div class="dialog-bar"><h2 id="modal-title">${esc(title)}</h2><button class="icon-button" type="button" data-close aria-label="Κλείσιμο">${icon("x")}</button></div>${body}`;
  d.querySelector("[data-close]").onclick = () => d.close();
  d.showModal();
  if (setup) setup(d);
  return d;
}
