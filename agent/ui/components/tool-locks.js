/**
 * components/tool-locks.js — reserve tools for certain aspects (/aspects/tool-locks). ⌘K → "Reserved tools".
 * A lock covers one tool, a group of tools or a feature; with no locks every aspect may use every tool. The same screen
 * switches tools off for everyone (tools_deny).
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const _panel = createOverlay({ id: 'tool-locks', title: 'Reserved tools', i18nKey: 'nav.tool_locks', icon: '⚿', onLoad: _load });

async function _load(body) {
  const d = await api('GET', '/aspects/tool-locks');
  const names = Object.fromEntries(d.aspects.map((a) => [a.id, a.name]));
  const rows = Object.entries(d.locks).map(([token, owners]) =>
    '<div class="mac-item" data-lock="' + esc(token) + '"><div class="mac-head"><span class="mac-name">' + esc(token) + '</span>' +
      '<button type="button" class="mac-del" title="Remove" aria-label="Remove the reservation">✕</button></div>' +
      '<div class="mac-desc">Only ' + esc(owners.map((o) => names[o] || o).join(', ')) + ' · ' +
        d.tools[token] + (d.tools[token] === 1 ? ' tool' : ' tools') + '</div></div>');
  rows.push(...d.off.map((token) =>
    '<div class="mac-item" data-off="' + esc(token) + '"><div class="mac-head"><span class="mac-name">' + esc(token) + '</span>' +
      '<button type="button" class="mac-del" title="Switch on" aria-label="Switch on">✕</button></div>' +
      '<div class="mac-desc">Switched off · ' + d.tools[token] + (d.tools[token] === 1 ? ' tool' : ' tools') + '</div></div>'));
  body.innerHTML =
    (rows.join('') || '<div class="sysdiag-muted">Nothing is reserved: every aspect may use every tool.</div>') +
    '<form class="mac-item"><div class="mac-params">' +
      '<label class="mac-param"><span>Tool, group or feature</span>' +
        '<input name="token" required list="tool-lock-choices" placeholder="group:web" autocomplete="off"></label>' +
      '<datalist id="tool-lock-choices">' + d.choices.map((c) => '<option value="' + esc(c) + '"></option>').join('') + '</datalist>' +
      d.aspects.map((a) => '<label class="mac-run"><input type="checkbox" name="aspect" value="' + esc(a.id) + '"> ' + esc(a.name) + '</label>').join('') +
      '<button type="submit" class="setup-btn">Reserve</button>' +
      '<button type="button" class="setup-btn lock-off">Switch off for all</button></div><div class="sysdiag-err" role="status"></div></form>';
  const form = body.querySelector('form');
  const save = (locks, off = d.off) => api('PUT', '/aspects/tool-locks', { locks, off }).then(() => _panel.load())
    .catch((e) => { form.querySelector('.sysdiag-err').textContent = 'Not saved: ' + e.message; });
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const owners = [...form.querySelectorAll('[name="aspect"]:checked')].map((c) => c.value);
    if (!owners.length) { form.querySelector('.sysdiag-err').textContent = 'Choose who may use it.'; return; }
    save({ ...d.locks, [form.elements.token.value.trim()]: owners });
  });
  form.querySelector('.lock-off').addEventListener('click', () => {
    if (form.reportValidity()) save(d.locks, [...new Set([...d.off, form.elements.token.value.trim()])]);
  });
  body.querySelectorAll('[data-off]').forEach((row) => row.querySelector('.mac-del').addEventListener('click', () => {
    save(d.locks, d.off.filter((t) => t !== row.dataset.off));
  }));
  body.querySelectorAll('[data-lock]').forEach((row) => row.querySelector('.mac-del').addEventListener('click', () => {
    const { [row.dataset.lock]: _removed, ...rest } = d.locks;
    save(rest);
  }));
}

export function openToolLocks() { _panel.show(); }
export function closeToolLocks() { _panel.hide(); }
