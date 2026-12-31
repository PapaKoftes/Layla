/**
 * components/automation.js — automation rules: "when this happens, do that" (BL-233, /automation).
 * ⌘K → "Automation rules".
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const EVENTS = {
  file_created: 'a new file appears in a watched folder',
  file_modified: 'a file changes in a watched folder',
  git_commit: 'Layla makes a git commit',
  rank_up: 'Layla reaches a new rank',
  schedule: 'on a schedule',
  manual: 'only when triggered by hand or a script',
};
const ACTIONS = {
  run_macro: 'run a macro',
  record_timeline: 'note it on the timeline',
  reindex: 're-index a code folder',
  log: 'write it to the log',
};
// Which extra fields each choice needs. `param` names the key stored in the rule's params.
const FIELDS = {
  glob: { label: 'Only files matching (optional)', placeholder: '*.md' },
  every_minutes: { label: 'Every … minutes', type: 'number', value: '1440', param: true, number: true },
  macro: { label: 'Macro', param: true, required: true },
  content: { label: 'Text', placeholder: 'what to note', param: true },
  root: { label: 'Folder (optional for commits)', placeholder: 'C:/projects/shelf', param: true },
};
const EVENT_FIELDS = { file_created: ['glob'], file_modified: ['glob'], schedule: ['every_minutes'] };
const ACTION_FIELDS = { run_macro: ['macro'], record_timeline: ['content'], reindex: ['root'] };

const _panel = createOverlay({ id: 'automation', title: 'Automation rules', i18nKey: 'nav.automation', icon: '⟲', onLoad: _load });
let _macros = [];

function _options(map, known) {
  return known.map((k) => '<option value="' + esc(k) + '">' + esc(map[k] || k) + '</option>').join('');
}

function _ruleHtml(r) {
  const p = r.params || {};
  const bits = [
    r.match_glob && 'files ' + r.match_glob,
    r.event === 'schedule' && 'every ' + (p.every_minutes || 1440) + ' min',
    p.macro, p.root, p.content,
    r.fire_count ? 'ran ' + r.fire_count + '×, last ' + new Date(r.last_fired * 1000).toLocaleString() : 'has not run yet',
  ].filter(Boolean);
  return '<div class="mac-item" data-rule="' + esc(r.id) + '">' +
    '<div class="mac-head"><span class="mac-name">' + esc(r.name) + '</span>' +
      '<label class="mac-run"><input type="checkbox" class="auto-on"' + (r.enabled ? ' checked' : '') + '> on</label>' +
      '<button type="button" class="mac-del" title="Delete rule" aria-label="Delete rule">✕</button></div>' +
    '<div class="mac-desc">When ' + esc(EVENTS[r.event] || r.event) + ' → ' + esc(ACTIONS[r.action] || r.action) + '</div>' +
    '<div class="mac-steps">' + esc(bits.join(' · ')) + '</div></div>';
}

function _renderFields(form) {
  const names = [...(EVENT_FIELDS[form.event.value] || []), ...(ACTION_FIELDS[form.action.value] || [])];
  form.querySelector('.auto-fields').innerHTML = names.map((n) => {
    const f = FIELDS[n];
    const control = n === 'macro'
      ? (_macros.length
        ? '<select name="macro">' + _macros.map((m) => '<option>' + esc(m.name) + '</option>').join('') + '</select>'
        : '<span class="sysdiag-muted">no macros saved yet</span>')
      : '<input name="' + n + '" type="' + (f.type || 'text') + '"' + (f.number ? ' min="5"' : '') +
        ' value="' + esc(f.value || '') + '" placeholder="' + esc(f.placeholder || '') + '">';
    return '<label class="mac-param"><span>' + esc(f.label) + '</span>' + control + '</label>';
  }).join('');
}

async function _add(form) {
  const out = form.querySelector('.auto-msg');
  const params = {};
  const names = [...(EVENT_FIELDS[form.event.value] || []), ...(ACTION_FIELDS[form.action.value] || [])];
  for (const n of names) {
    const value = form.elements[n] ? form.elements[n].value.trim() : '';
    if (FIELDS[n].required && !value) { out.textContent = 'Choose a ' + FIELDS[n].label.toLowerCase() + ' first.'; return; }
    if (FIELDS[n].param && value) params[n] = FIELDS[n].number ? Number(value) : value;
  }
  if (form.action.value === 'reindex' && !params.root && form.event.value !== 'git_commit') {
    out.textContent = 'Say which folder to re-index.';
    return;
  }
  try {
    await api('POST', '/automation/rules', {
      name: form.elements.name.value.trim(), event: form.event.value, action: form.action.value,
      match_glob: form.elements.glob ? form.elements.glob.value.trim() : '', params,
    });
    _panel.load();
  } catch (e) { out.textContent = 'Not saved: ' + e.message; }
}

async function _load(body) {
  const [d, m] = await Promise.all([api('GET', '/automation/rules'), api('GET', '/macros').catch(() => ({}))]);
  _macros = m.macros || [];
  body.innerHTML =
    ((d.rules || []).map(_ruleHtml).join('') || '<div class="sysdiag-muted">No rules yet. A rule does one thing whenever something happens.</div>') +
    '<form class="mac-item auto-form"><div class="mac-params">' +
      '<label class="mac-param"><span>Name</span><input name="name" required placeholder="Re-index after commits"></label>' +
      '<label class="mac-param"><span>When</span><select name="event">' + _options(EVENTS, d.event_types || []) + '</select></label>' +
      '<label class="mac-param"><span>Do</span><select name="action">' + _options(ACTIONS, d.action_types || []) + '</select></label>' +
      '<span class="auto-fields"></span>' +
      '<button type="submit" class="setup-btn">Add rule</button></div><div class="sysdiag-err auto-msg" role="status"></div></form>';
  const form = body.querySelector('form');
  form.event.addEventListener('change', () => _renderFields(form));
  form.action.addEventListener('change', () => _renderFields(form));
  form.addEventListener('submit', (e) => { e.preventDefault(); _add(form); });
  _renderFields(form);
  body.querySelectorAll('[data-rule]').forEach((row) => {
    const url = '/automation/rules/' + encodeURIComponent(row.dataset.rule);
    const run = (p) => p.then(() => _panel.load()).catch((e) => { form.querySelector('.auto-msg').textContent = e.message; });
    row.querySelector('.auto-on').addEventListener('change', (e) => run(api('POST', url + '/enabled?enabled=' + e.target.checked)));
    row.querySelector('.mac-del').addEventListener('click', () => { if (window.confirm('Delete this rule?')) run(api('DELETE', url)); });
  });
}

export function openAutomation() { _panel.show(); }
export function closeAutomation() { _panel.hide(); }
