/**
 * components/overlay-shell.js — the dialog frame shared by overlay panels: backdrop, title row, refresh, esc chip.
 * Escape is listened for on document while open, because focus may still be on <body> (BL-386).
 */

export function esc(s) {
  const d = document.createElement('div');
  d.textContent = s == null ? '' : String(s);
  return d.innerHTML.replace(/"/g, '&quot;');
}

/** fetch → JSON; throws with the server's own reason on an HTTP error or `ok: false`. */
export async function api(method, url, body) {
  const r = await fetch(url, {
    method,
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.ok === false) {
    throw new Error(typeof d.detail === 'string' ? d.detail : d.error || 'HTTP ' + r.status);
  }
  return d;
}

/** onLoad(body) fills the panel each time it opens or is refreshed; an error it throws is shown in the panel. */
export function createOverlay({ id, title, i18nKey, icon, onLoad }) {
  let root = null;
  let open = false;

  async function load() {
    const body = root.querySelector('.mac-body');
    try {
      await onLoad(body);
    } catch (e) {
      body.innerHTML = '<div class="sysdiag-err">error — ' + esc(e.message || e) + '</div>';
    }
  }
  function onKey(e) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); hide(); }
  }
  function build() {
    root = document.createElement('div');
    root.id = id;
    root.className = 'cmdp-backdrop sysdiag-backdrop';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', title);
    root.hidden = true;
    const label = (window.t && window.t(i18nKey)) || title;
    root.innerHTML =
      '<div class="cmdp-panel sysdiag-panel mkt-panel" role="document">' +
        '<div class="cmdp-search-row"><span class="cmdp-search-icon" aria-hidden="true">' + esc(icon) + '</span>' +
          '<span class="sysdiag-title" data-i18n="' + esc(i18nKey) + '">' + esc(label === i18nKey ? title : label) + '</span>' +
          '<button type="button" class="sysdiag-refresh">refresh</button>' +
          '<button type="button" class="cmdp-esc" aria-label="Close">esc</button></div>' +
        '<div class="mac-body"><div class="sysdiag-muted">loading…</div></div>' +
      '</div>';
    document.body.appendChild(root);
    root.addEventListener('mousedown', (e) => { if (e.target === root) hide(); });
    root.querySelector('.cmdp-esc').addEventListener('click', hide);
    root.querySelector('.sysdiag-refresh').addEventListener('click', load);
  }
  function show() {
    if (!root) build();
    if (open) return;
    open = true;
    document.addEventListener('keydown', onKey, true);
    root.hidden = false;
    load();
  }
  function hide() {
    if (!open) return;
    open = false;
    document.removeEventListener('keydown', onKey, true);
    root.hidden = true;
  }
  return { show, hide, load };
}
