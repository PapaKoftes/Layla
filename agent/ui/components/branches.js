/**
 * components/branches.js — what a forked chat and its parent (or a sibling fork) said differently. Opened from the ⇄ on
 * a forked chat in the rail (/conversations/{id}/branches, /compare).
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const _panel = createOverlay({ id: 'branches', title: 'Compare branches', i18nKey: 'nav.branches', icon: '⇄', onLoad: _load });
let _id = '';
let _other = '';
const _url = (id) => '/conversations/' + encodeURIComponent(id);

function _side(title, messages) {
  return '<div class="mac-item"><div class="mac-name">' + esc(title) + '</div>' +
    (messages.map((m) => '<div class="mac-desc"><b>' + esc(m.role) + '</b> ' + esc(m.content) + '</div>').join('') ||
      '<div class="mac-desc">Nothing after the shared part.</div>') + '</div>';
}

async function _load(body) {
  const parent = (await api('GET', _url(_id) + '/branches')).parent_id;
  if (!parent) throw new Error('the chat it was forked from no longer exists');
  const siblings = (await api('GET', _url(parent) + '/branches')).branches.filter((b) => b.id !== _id);
  const choices = [{ id: parent, title: 'The original chat' }, ...siblings];
  if (!choices.some((c) => c.id === _other)) _other = parent;
  const d = await api('GET', _url(_id) + '/compare/' + encodeURIComponent(_other));
  body.innerHTML = '<label class="mac-param"><span>Compare with</span><select>' +
    choices.map((c) => '<option value="' + esc(c.id) + '"' + (c.id === _other ? ' selected' : '') + '>' + esc(c.title || 'Untitled') + '</option>').join('') +
    '</select></label><div class="sysdiag-muted">' + Number(d.common_prefix_len) + ' messages in common, then:</div>' +
    '<div class="branch-sides">' + _side('This branch', d.a_divergent) + _side('The other one', d.b_divergent) + '</div>';
  body.querySelector('select').addEventListener('change', (e) => { _other = e.target.value; _panel.load(); });
}

export function openBranches(id) { _id = String(id); _other = ''; _panel.show(); }
export function closeBranches() { _panel.hide(); }
