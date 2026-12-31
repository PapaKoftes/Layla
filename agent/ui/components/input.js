/**
 * components/input.js — Input field behavior, @mention dropdown, URL detection,
 * file attachments, theme/sidebar toggles, chat export/search, and diff viewer.
 *
 * Converted from js/layla-input.js (IIFE -> ES module).
 * Depends on: services/utils.js (escapeHtml, showToast, laylaConfirm),
 *             components/aspect.js (ASPECTS)
 */

import { escapeHtml, showToast, laylaConfirm } from '../services/utils.js';
import { ASPECTS } from './aspect.js';

// ── Prompt history ──────────────────────────────────────────────────────────
let _promptHistoryList = null;
let _promptHistoryIdx = -1;

function _ensurePromptHistory() {
  if (_promptHistoryList) return Promise.resolve();
  // Real endpoint is /history → {prompts:[{id,prompt,aspect,created_at}, ...]}
  // (newest first). The UI recalls plain strings, so map to .prompt.
  return fetch('/history')
    .then(r => r.json())
    .then(d => {
      const arr = Array.isArray(d && d.prompts) ? d.prompts : [];
      _promptHistoryList = arr
        .map(p => (p && typeof p === 'object') ? (p.prompt || '') : String(p || ''))
        .filter(Boolean);
      _promptHistoryIdx = -1;
    })
    .catch(() => {
      _promptHistoryList = [];
      _promptHistoryIdx = -1;
    });
}

// ── Mention dropdown ────────────────────────────────────────────────────────
let _mentionActive = false;
let _mentionIdx = 0;

function _getMentionQuery(val) {
  const m = val.match(/(?:^|\s)@(\w*)$/);
  return m ? m[1].toLowerCase() : null;
}

function _showMentionDropdown(query) {
  const dd = document.getElementById('mention-dropdown');
  if (!dd) return;
  // ASPECTS is the LIVE roster: the 6 built-ins first, then the operator's custom aspects
  // (aspect.js::mergeCustomAspects). So @-completing a custom name works with no extra wiring.
  const filtered = query === ''
    ? ASPECTS.slice()
    : ASPECTS.filter(a => a.id.startsWith(query) || String(a.name || '').toLowerCase().startsWith(query));
  if (!filtered.length) { _hideMentionDropdown(); return; }
  _mentionActive = true;
  window._mentionActive = true;
  _mentionIdx = 0;
  // Every field here can now be OPERATOR INPUT (a custom aspect's name/sigil/tagline), so the row
  // is escaped and the click is bound as a real listener instead of an inline handler string —
  // the old `onmousedown="..._pickMention('<id>')"` interpolated a value into executable markup.
  dd.innerHTML = filtered.map((a, i) => {
    return '<div class="mention-item' + (i === 0 ? ' active' : '') + '" data-id="' + escapeHtml(a.id) + '">'
      + '<span class="mention-sym">' + escapeHtml(a.sym || '') + '</span>'
      + '<span class="mention-name">' + escapeHtml(a.name || '') + '</span>'
      + '<span class="mention-desc">' + escapeHtml(a.desc || '') + '</span>'
      + '</div>';
  }).join('');
  dd.querySelectorAll('.mention-item').forEach((el) => {
    el.addEventListener('mousedown', (ev) => {
      ev.preventDefault();
      _pickMention(el.getAttribute('data-id'));
    });
  });
  dd.classList.add('open');
  dd._filtered = filtered;
}

function _hideMentionDropdown() {
  const dd = document.getElementById('mention-dropdown');
  if (dd) { dd.classList.remove('open'); dd.innerHTML = ''; }
  _mentionActive = false;
  window._mentionActive = false;
  _mentionIdx = 0;
}

function _moveMentionDropdown(dir) {
  const dd = document.getElementById('mention-dropdown');
  if (!dd || !_mentionActive) return;
  const items = dd.querySelectorAll('.mention-item');
  if (!items.length) return;
  if (items[_mentionIdx]) items[_mentionIdx].classList.remove('active');
  _mentionIdx = (_mentionIdx + dir + items.length) % items.length;
  if (items[_mentionIdx]) items[_mentionIdx].classList.add('active');
  if (items[_mentionIdx]) items[_mentionIdx].scrollIntoView({ block: 'nearest' });
}

export function _pickMention(aspectId) {
  const input = document.getElementById('msg-input');
  if (!input) return;
  input.value = input.value.replace(/(?:^|\s)@\w*$/, m => {
    const prefix = m.charAt(0) === '@' ? '' : m.charAt(0);
    return prefix + '@' + aspectId + ' ';
  });
  _hideMentionDropdown();
  input.focus();
  if (typeof window.toggleSendButton === 'function') window.toggleSendButton();
}

// ── Input event handlers ────────────────────────────────────────────────────
export function onInputChange(e) {
  if (typeof window.toggleSendButton === 'function') window.toggleSendButton();
  const val = e.target.value;
  _checkUrlInInput(val);
  const query = _getMentionQuery(val);
  if (query !== null) {
    _showMentionDropdown(query);
  } else {
    _hideMentionDropdown();
  }
}

export function _isEnterKey(e) {
  return e.key === 'Enter' || e.keyCode === 13;
}

export function onInputKeydown(e) {
  if (e.ctrlKey || e.metaKey) {
    // Ctrl/⌘+K is reserved for the command palette (handled globally in bootstrap.js) — do NOT
    // bind it here to "clear input"; that shadowed the palette and mislabeled the shortcut.
    if (e.key === 'r') { e.preventDefault(); if (typeof window.retryLastMessage === 'function') window.retryLastMessage(); return; }
    if (e.key === '/') { e.preventDefault(); showPanelTab('help'); return; }
    if (e.key === 'f') { e.preventDefault(); openChatSearch(); return; }
  }
  if (!_mentionActive && e.key === 'ArrowUp' && !e.shiftKey) {
    const inp = document.getElementById('msg-input');
    if (inp && (inp.selectionStart || 0) === 0) {
      e.preventDefault();
      _ensurePromptHistory().then(() => {
        if (!_promptHistoryList || !_promptHistoryList.length) return;
        _promptHistoryIdx = _promptHistoryIdx < 0 ? 0 : Math.min(_promptHistoryList.length - 1, _promptHistoryIdx + 1);
        inp.value = _promptHistoryList[_promptHistoryIdx] || '';
        if (typeof window.toggleSendButton === 'function') window.toggleSendButton();
      });
      return;
    }
  }
  if (!_mentionActive && e.key === 'ArrowDown' && !e.shiftKey) {
    const inp = document.getElementById('msg-input');
    if (inp && _promptHistoryIdx >= 0 && (inp.selectionStart || 0) === (inp.value || '').length) {
      e.preventDefault();
      _promptHistoryIdx--;
      if (_promptHistoryIdx < 0) {
        inp.value = '';
        _promptHistoryIdx = -1;
        if (typeof window.toggleSendButton === 'function') window.toggleSendButton();
        return;
      }
      inp.value = _promptHistoryList[_promptHistoryIdx] || '';
      if (typeof window.toggleSendButton === 'function') window.toggleSendButton();
      return;
    }
  }
  if (_mentionActive) {
    if (e.key === 'ArrowDown') { e.preventDefault(); _moveMentionDropdown(1); return; }
    if (e.key === 'ArrowUp')   { e.preventDefault(); _moveMentionDropdown(-1); return; }
    if (e.key === 'Tab' || _isEnterKey(e)) {
      const dd = document.getElementById('mention-dropdown');
      if (dd && _mentionActive) {
        e.preventDefault();
        const items = dd.querySelectorAll('.mention-item');
        const id = items[_mentionIdx] && items[_mentionIdx].dataset && items[_mentionIdx].dataset.id;
        if (id) _pickMention(id);
        return;
      }
    }
    if (e.key === 'Escape') { _hideMentionDropdown(); return; }
  }
}

// ── URL chip ────────────────────────────────────────────────────────────────
let _laylaPendingUrl = null;

function _checkUrlInInput(val) {
  const chip = document.getElementById('url-detect-chip');
  if (!chip) return;
  const s = String(val || '');
  const m = s.match(/https?:\/\/[^\s<>"']{4,}/i);
  if (m) {
    _laylaPendingUrl = m[0];
    try {
      const u = new URL(m[0]);
      const d = document.getElementById('url-chip-domain');
      if (d) d.textContent = u.hostname;
    } catch (_) {}
    chip.style.display = 'flex';
  } else {
    _laylaPendingUrl = null;
    chip.style.display = 'none';
  }
}

export function dismissUrlChip() {
  const chip = document.getElementById('url-detect-chip');
  if (chip) chip.style.display = 'none';
  _laylaPendingUrl = null;
}

export function acceptUrlFetch() {
  if (!_laylaPendingUrl) { showToast('No URL detected in the input'); return; }
  const input = document.getElementById('msg-input');
  if (input) {
    const pre = String(input.value || '').replace(/https?:\/\/[^\s<>"']+/i, '').trim();
    input.value = (pre ? pre + '\n\n' : '') + 'Fetch and summarize this URL:\n' + _laylaPendingUrl;
    try { if (typeof window.toggleSendButton === 'function') window.toggleSendButton(); } catch (_) {}
  }
  dismissUrlChip();
  showToast('URL added to message — press Send');
}

// ── File attachments ────────────────────────────────────────────────────────
// Pending image for the Vision door. An attached IMAGE is read as a data-URI and sent as
// `image_base64` on the next turn (the /agent multimodal path, which the backend already wires
// into _get_image_context) rather than dumped into the text box as raw bytes — reading a binary
// image with readAsText produced garbage the model could never use.
let _pendingImageB64 = '';
let _pendingImageName = '';

function _ingestAttachment(f, verb) {
  if (!f) return;
  const isImage = String(f.type || '').startsWith('image/');
  const r = new FileReader();
  r.onload = () => {
    if (isImage) {
      _pendingImageB64 = String(r.result || '');
      _pendingImageName = f.name || 'image';
      try { window.laylaPendingImageB64 = _pendingImageB64; } catch (_) {}
      _renderImageChip();
      showToast(verb + ' ' + _pendingImageName + ' — sent with your next message');
    } else {
      const text = String(r.result || '').slice(0, 120000);
      const mi = document.getElementById('msg-input');
      if (mi) mi.value = (mi.value ? mi.value + '\n\n' : '') + '--- file: ' + f.name + ' ---\n' + text;
      showToast(verb + ' ' + f.name);
    }
    try { if (typeof window.toggleSendButton === 'function') window.toggleSendButton(); } catch (_) {}
  };
  if (isImage) r.readAsDataURL(f); else r.readAsText(f);
}

export function attachFile(inp) {
  const f = inp && inp.files && inp.files[0];
  if (!f) return;
  _ingestAttachment(f, 'Attached');
  inp.value = '';
}

export function handleFileDrop(ev) {
  try { ev.preventDefault(); } catch (_) {}
  const area = document.getElementById('input-area-drop');
  if (area) area.style.borderColor = '';
  const fl = ev.dataTransfer && ev.dataTransfer.files;
  if (!fl || !fl.length) return;
  _ingestAttachment(fl[0], 'Dropped');
}

// Pending-image indicator in the pre-built #file-context-chips tray. Styled with theme tokens so it
// tracks light/dark automatically; the ✕ (reusing .url-chip-dismiss) clears the pending image.
function _renderImageChip() {
  const tray = document.getElementById('file-context-chips');
  if (!tray) return;
  tray.style.display = 'flex';
  tray.innerHTML = '';
  const chip = document.createElement('span');
  chip.style.cssText = 'display:inline-flex;align-items:center;gap:6px;background:var(--code-bg);border:1px solid var(--asp);border-radius:3px;padding:3px 10px;color:var(--text)';
  const label = document.createElement('span');
  label.textContent = '🖼 ' + _pendingImageName;
  const x = document.createElement('button');
  x.className = 'url-chip-dismiss';
  x.type = 'button';
  x.title = 'Remove image';
  x.textContent = '✕';
  x.addEventListener('click', clearPendingImage);
  chip.appendChild(label);
  chip.appendChild(x);
  tray.appendChild(chip);
}

export function getPendingImage() { return _pendingImageB64; }

export function clearPendingImage() {
  _pendingImageB64 = '';
  _pendingImageName = '';
  try { window.laylaPendingImageB64 = ''; } catch (_) {}
  const tray = document.getElementById('file-context-chips');
  if (tray) { tray.innerHTML = ''; tray.style.display = 'none'; }
}

try { window.laylaClearPendingImage = clearPendingImage; } catch (_) {}

// ── Theme system ────────────────────────────────────────────────────────────
// Three ships-in-the-box themes. 'dark' (Gothic, default) carries no class; the
// others map to a body class defined in layla-rebuild.css. Backward-compatible
// with the old 'light'/'dark' localStorage values.
// 'dark' (Gothic, default) carries no class; the rest map to a body class in
// layla-rebuild.css. 'custom' is user-built (tokens injected from localStorage).
// Backward-compatible with the old 'light'/'dark' localStorage values.
const THEME_CLASS = {
  dark: '', light: 'theme-light', obsidian: 'theme-obsidian',
  ivory: 'theme-ivory', amber: 'theme-amber', aspectual: 'theme-aspectual',
  ash: 'theme-ash', synthwave: 'theme-synthwave', parchment: 'theme-parchment', custom: 'theme-custom',
};
const THEME_LABEL = {
  dark: 'Gothic Dark', light: 'Soft Day', obsidian: 'Obsidian',
  ivory: 'Ivory', amber: 'Amber', aspectual: 'Aspectual',
  ash: 'Ash', synthwave: 'Synthwave', parchment: 'Parchment', custom: 'Custom',
};
const THEME_GLYPH = {
  dark: '◐', light: '☀', obsidian: '◑', ivory: '☼', amber: '◉', aspectual: '❈',
  ash: '◍', synthwave: '◆', parchment: '❧', custom: '✎',
};
const _THEME_CLASSES = Object.keys(THEME_CLASS).map(function (k) { return THEME_CLASS[k]; }).filter(Boolean);
export const LAYLA_THEMES = Object.keys(THEME_CLASS);   // every selectable theme
const CYCLE_THEMES = ['dark', 'light', 'obsidian'];      // the ◐ quick-cycle (the rest live in Settings)

// ── Custom theme (the in-app Theme Builder) ───────────────────────────────────
const CUSTOM_TOKENS = ['--bg', '--bg2', '--surface', '--surface-2', '--surface-3', '--border', '--border-2',
  '--code-bg', '--text', '--text-dim', '--text-faint', '--accent', '--accent-2', '--accent-text'];
export function getCustomTheme() {
  try { return Object.assign({}, JSON.parse(localStorage.getItem('layla_custom_theme') || '{}')); }
  catch (_) { return {}; }
}
export function applyCustomTheme(tokens) {
  const t = tokens || getCustomTheme();
  let css = 'body.theme-custom{';
  CUSTOM_TOKENS.forEach(function (k) { if (t[k]) css += k + ':' + t[k] + ';'; });
  css += '}';
  let el = document.getElementById('layla-custom-theme-css');
  if (!el) { el = document.createElement('style'); el.id = 'layla-custom-theme-css'; document.head.appendChild(el); }
  el.textContent = css;
}
/** Seed the custom palette from the CURRENTLY rendered theme so "Custom" starts as a copy, not blank. */
export function seedCustomFromCurrent() {
  if (Object.keys(getCustomTheme()).length) return getCustomTheme();   // already has edits
  const cs = getComputedStyle(document.body); const t = {};
  CUSTOM_TOKENS.forEach(function (k) { const v = cs.getPropertyValue(k).trim(); if (v) t[k] = v; });
  try { localStorage.setItem('layla_custom_theme', JSON.stringify(t)); } catch (_) {}
  applyCustomTheme(t); return t;
}
export function setCustomToken(key, value) {
  const t = getCustomTheme(); t[key] = value;
  try { localStorage.setItem('layla_custom_theme', JSON.stringify(t)); } catch (_) {}
  applyCustomTheme(t);
  let cur = 'dark'; try { cur = localStorage.getItem('layla_theme') || 'dark'; } catch (_) {}
  if (cur !== 'custom') applyTheme('custom');   // first edit switches you into Custom so it shows live
  return t;
}
export function resetCustomTheme() {
  try { localStorage.removeItem('layla_custom_theme'); } catch (_) {}
  applyCustomTheme({});
  return {};
}

// Only a bare CSS colour value may land in the injected rule — never arbitrary text, since
// import codes are pasted/shared (untrusted). Blocks CSS-injection like "#fff;}body{display:none".
const _COLOR_RE = /^#[0-9a-f]{3,8}$|^rgba?\([\d.,%\s/]+\)$|^hsla?\([\d.,%\s/]+\)$/i;

/** Export the current custom palette (filling unset tokens from what's rendered) as CSS + a
 *  portable base64 code others can paste back via importCustomThemeCode. */
export function exportCustomTheme() {
  const stored = getCustomTheme();
  const cs = getComputedStyle(document.body);
  const full = {};
  CUSTOM_TOKENS.forEach(function (k) { full[k] = (stored[k] || cs.getPropertyValue(k).trim()); });
  const css = 'body.theme-custom {\n' + CUSTOM_TOKENS.map(function (k) { return '  ' + k + ': ' + full[k] + ';'; }).join('\n') + '\n}';
  let code = '';
  try { code = 'layla:' + btoa(JSON.stringify(full)); } catch (_) {}
  return { css: css, code: code, tokens: full };
}

/** Import a code from exportCustomTheme: only validated colour values are applied. Returns bool. */
export function importCustomThemeCode(code) {
  let raw = String(code || '').trim();
  if (raw.indexOf('layla:') === 0) raw = raw.slice(6);
  let obj = null;
  try { obj = JSON.parse(atob(raw)); } catch (_) { return false; }
  if (!obj || typeof obj !== 'object') return false;
  const t = {};
  CUSTOM_TOKENS.forEach(function (k) {
    const v = obj[k];
    if (typeof v === 'string' && _COLOR_RE.test(v.trim())) t[k] = v.trim();
  });
  if (!Object.keys(t).length) return false;
  try { localStorage.setItem('layla_custom_theme', JSON.stringify(t)); } catch (_) {}
  applyCustomTheme(t);
  applyTheme('custom');
  return true;
}

try {
  window.laylaGetCustomTheme = getCustomTheme; window.laylaSetCustomToken = setCustomToken;
  window.laylaResetCustomTheme = resetCustomTheme; window.laylaSeedCustomFromCurrent = seedCustomFromCurrent;
  window.laylaCustomTokens = CUSTOM_TOKENS;
  window.laylaExportCustomTheme = exportCustomTheme; window.laylaImportCustomThemeCode = importCustomThemeCode;
} catch (_) {}

export function applyTheme(name) {
  if (!Object.prototype.hasOwnProperty.call(THEME_CLASS, name)) name = 'dark';
  const b = document.body;
  _THEME_CLASSES.forEach(function (c) { b.classList.remove(c); });
  if (THEME_CLASS[name]) b.classList.add(THEME_CLASS[name]);
  if (name === 'custom') { seedCustomFromCurrent(); applyCustomTheme(); }
  try { localStorage.setItem('layla_theme', name); } catch (_) {}
  // Reflect state on every theme control (header + topbar share data-action).
  document.querySelectorAll('[data-action~="toggleTheme"]').forEach(function (btn) {
    btn.title = 'Theme: ' + THEME_LABEL[name] + ' — click to cycle';
    btn.setAttribute('aria-label', 'Theme: ' + THEME_LABEL[name] + ', click to cycle');
    if (btn.textContent && THEME_GLYPH[name]) btn.textContent = THEME_GLYPH[name];
  });
  // Let aspect coloring re-derive for the new ground (obsidian/amber use bright hues).
  try { window.dispatchEvent(new CustomEvent('layla:theme', { detail: { theme: name } })); } catch (_) {}
  return name;
}
try { window.laylaApplyTheme = applyTheme; } catch (_) {}

export function toggleTheme() {
  let cur = 'dark';
  try { cur = localStorage.getItem('layla_theme') || 'dark'; } catch (_) {}
  const i = CYCLE_THEMES.indexOf(cur);   // -1 when on a Settings-only preset -> ◐ returns to Gothic
  return applyTheme(CYCLE_THEMES[(i + 1) % CYCLE_THEMES.length]);
}

// ── Accessibility toggles ─────────────────────────────────────────────────────
// User-controlled (not just OS prefers-*): high contrast, larger targets, legible
// font, underline links. Persisted as one JSON blob; applied as body classes that
// layla-rebuild.css styles. Motion + text-size stay on the existing appearance
// channel (data-anim / html font-size) to avoid a second source of truth.
const A11Y_FLAGS = ['contrast', 'targets', 'legible', 'underline'];
export function getA11y() {
  try { return Object.assign({}, JSON.parse(localStorage.getItem('layla_a11y') || '{}')); }
  catch (_) { return {}; }
}
export function applyA11y(flags) {
  const f = flags || getA11y();
  A11Y_FLAGS.forEach(function (k) { document.body.classList.toggle('a11y-' + k, !!f[k]); });
  return f;
}
export function setA11y(key, value) {
  const f = getA11y();
  f[key] = !!value;
  try { localStorage.setItem('layla_a11y', JSON.stringify(f)); } catch (_) {}
  applyA11y(f);
  return f;
}
try { window.laylaApplyA11y = applyA11y; window.laylaSetA11y = setA11y; window.laylaGetA11y = getA11y; } catch (_) {}

export function toggleSidebarCompact() {
  const sb = document.querySelector('.sidebar');
  if (sb) sb.classList.toggle('compact');
}

export function toggleMobileSidebar() {
  const sb = document.querySelector('.sidebar');
  if (!sb) return;
  const isOpen = sb.classList.contains('mobile-open');
  const bd = document.getElementById('sidebar-backdrop');
  if (isOpen) {
    sb.classList.remove('mobile-open');
    if (bd) { bd.classList.remove('visible'); bd.setAttribute('aria-hidden', 'true'); }
  } else {
    sb.classList.add('mobile-open');
    if (bd) { bd.classList.add('visible'); bd.setAttribute('aria-hidden', 'false'); }
    closeRightPanel();
  }
}

export function closeMobileSidebar() {
  const sb = document.querySelector('.sidebar');
  if (sb) sb.classList.remove('mobile-open');
  const bd = document.getElementById('sidebar-backdrop');
  if (bd) { bd.classList.remove('visible'); bd.setAttribute('aria-hidden', 'true'); }
}

export function toggleRightPanel() {
  const rp = document.getElementById('layla-right-panel');
  if (!rp) return;
  const isOpen = rp.classList.contains('rp-open');
  const bd = document.getElementById('rp-backdrop');
  if (isOpen) {
    rp.classList.remove('rp-open');
    if (bd) { bd.classList.remove('visible'); bd.setAttribute('aria-hidden', 'true'); }
  } else {
    rp.classList.add('rp-open');
    if (bd) { bd.classList.add('visible'); bd.setAttribute('aria-hidden', 'false'); }
    closeMobileSidebar();
    // Refresh whatever tab is already active. Opening the panel via the toggle (rather than a
    // tab click or openOverlayPanel) never fired the per-panel data-load hook, so the default-active
    // tab — Dashboard/Status — sat on its "Loading…" placeholders forever. Route through
    // showMainPanel so the active tab always loads its data when the panel becomes visible.
    try {
      const activePage = rp.querySelector('.rcp-page.active');
      const main = activePage && activePage.getAttribute('data-rcp');
      if (main && typeof window.showMainPanel === 'function') window.showMainPanel(main);
    } catch (_e) { /* non-fatal */ }
  }
}

export function closeRightPanel() {
  const rp = document.getElementById('layla-right-panel');
  if (rp) rp.classList.remove('rp-open');
  const bd = document.getElementById('rp-backdrop');
  if (bd) { bd.classList.remove('visible'); bd.setAttribute('aria-hidden', 'true'); }
}

export function openOverlayPanel(tab) {
  const rp = document.getElementById('layla-right-panel');
  const bd = document.getElementById('rp-backdrop');
  if (rp) rp.classList.add('rp-open');
  if (bd) { bd.classList.add('visible'); bd.setAttribute('aria-hidden', 'false'); }
  if (typeof window.showMainPanel === 'function') window.showMainPanel(tab);
  closeMobileSidebar();
}

// ── Chat export / clear / fill / CLI help ───────────────────────────────────
export function exportChat() {
  const chat = document.getElementById('chat');
  if (!chat) return;
  let md = '# Layla chat export\n\n';
  chat.querySelectorAll('.msg').forEach(row => {
    const lab = row.querySelector('.msg-label');
    const bub = row.querySelector('.msg-bubble');
    const role = (lab && lab.textContent && lab.textContent.indexOf('You') >= 0) ? 'You' : 'Layla';
    md += '## ' + role + '\n\n' + (bub ? String(bub.innerText || '').trim() : '') + '\n\n';
  });
  try {
    const blob = new Blob([md], { type: 'text/markdown' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'layla-chat-export.md';
    a.click();
    URL.revokeObjectURL(a.href);
    showToast('Export downloaded');
  } catch (_) {
    showToast('Export failed');
  }
}

export async function clearChat() {
  if (!(await laylaConfirm('Clear the chat panel?'))) return;
  const chat = document.getElementById('chat');
  if (chat) {
    chat.innerHTML = '<div id="chat-empty">' + (typeof window.renderPromptTilesAndEmptyState === 'function' ? window.renderPromptTilesAndEmptyState() : '') + '</div>';
  }
}

export function fillPrompt(prefix) {
  const inp = document.getElementById('msg-input');
  if (!inp) return;
  inp.value = String(prefix || '');
  try { inp.focus(); if (typeof window.toggleSendButton === 'function') window.toggleSendButton(); } catch (_) {}
}

export function openCliHelp() {
  showToast('Open a terminal in the Layla repo and start the server (see README Quick start). UI: Settings use /settings.');
}

// ── Chat search ─────────────────────────────────────────────────────────────
let _laylaChatSearchMatches = [];
let _laylaChatSearchIdx = -1;

function _clearSearchHighlights() {
  document.querySelectorAll('.msg-bubble.search-hit').forEach(e => e.classList.remove('search-hit'));
}

export function openChatSearch() {
  const o = document.getElementById('chat-search-overlay');
  if (o) o.style.display = 'flex';
  const inp = document.getElementById('chat-search-input');
  if (inp) { inp.value = ''; inp.focus(); }
  _laylaChatSearchMatches = [];
  _laylaChatSearchIdx = -1;
  _clearSearchHighlights();
}

export function closeChatSearch() {
  const o = document.getElementById('chat-search-overlay');
  if (o) o.style.display = 'none';
  _clearSearchHighlights();
}

export function onChatSearchInput(q) {
  _laylaChatSearchMatches = [];
  _laylaChatSearchIdx = -1;
  _clearSearchHighlights();
  const chat = document.getElementById('chat');
  if (!chat) return;
  const Q = String(q || '').trim().toLowerCase();
  if (!Q) return;
  const els = chat.querySelectorAll('.msg-bubble');
  for (let i = 0; i < els.length; i++) {
    if ((els[i].textContent || '').toLowerCase().indexOf(Q) >= 0) _laylaChatSearchMatches.push(els[i]);
  }
  if (_laylaChatSearchMatches.length) {
    _laylaChatSearchIdx = 0;
    const cur = _laylaChatSearchMatches[0];
    if (cur) { cur.classList.add('search-hit'); cur.scrollIntoView({ block: 'center' }); }
  }
}

export function chatSearchNext() {
  if (!_laylaChatSearchMatches.length) return;
  _clearSearchHighlights();
  _laylaChatSearchIdx = (_laylaChatSearchIdx + 1) % _laylaChatSearchMatches.length;
  const cur = _laylaChatSearchMatches[_laylaChatSearchIdx];
  if (cur) { cur.classList.add('search-hit'); cur.scrollIntoView({ block: 'center' }); }
}

// ── Diff viewer ─────────────────────────────────────────────────────────────
let _laylaDiffApprovalId = '';

export function closeDiffViewer() {
  const o = document.getElementById('diff-overlay');
  if (o) o.style.display = 'none';
  _laylaDiffApprovalId = '';
}

export function confirmApplyFile() {
  if (!_laylaDiffApprovalId) {
    showToast('Use Approvals panel — no preview approval id bound');
    closeDiffViewer();
    return;
  }
  window.fetchWithTimeout('/approve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: _laylaDiffApprovalId }),
  }, 20000)
    .then(r => r.json().then(d => ({ r, d })))
    .then(x => {
      if (x.r.ok && x.d && x.d.ok) {
        showToast('Applied');
        closeDiffViewer();
        try { if (typeof window.refreshApprovals === 'function') window.refreshApprovals(); } catch (_) {}
      } else showToast((x.d && x.d.error) || 'Approve failed');
    })
    .catch(() => showToast('Approve failed'));
}

export function closeBatchDiffViewer() {
  const o = document.getElementById('batch-diff-overlay');
  if (o) o.style.display = 'none';
}

export function confirmApplyBatch() {
  showToast('Approve each pending item in the Approvals panel (batch id wiring is server-side)');
  closeBatchDiffViewer();
}

// ── Panel navigation helpers ────────────────────────────────────────────────
const _LEGACY_PANEL_TO_RTA = {
  approvals: ['prefs'],
  health: ['status'],
  models: ['workspace', 'models'],
  knowledge: ['workspace', 'knowledge'],
  plugins: ['workspace', 'plugins'],
  study: ['workspace', 'study'],
  memory: ['workspace', 'memory'],
  research: ['research'],
};

export function showPanelTab(tab) {
  const m = _LEGACY_PANEL_TO_RTA[tab];
  if (m) {
    if (m[1] && typeof window.showWorkspaceSubtab === 'function') window.showWorkspaceSubtab(m[1]);
    else if (typeof window.showMainPanel === 'function') window.showMainPanel(m[0]);
    return;
  }
  if (typeof window.showMainPanel === 'function') window.showMainPanel('prefs');
}

export function focusResearchPanel() {
  if (typeof window.showMainPanel === 'function') window.showMainPanel('research');
  const panel = document.getElementById('research-mission-panel');
  if (panel) {
    panel.scrollIntoView({ behavior: 'smooth' });
    if (typeof window.refreshMissionStatus === 'function') {
      window.refreshMissionStatus().then(() => {
        if (typeof window.showResearchTab === 'function') window.showResearchTab('summary');
      });
    }
  }
}
