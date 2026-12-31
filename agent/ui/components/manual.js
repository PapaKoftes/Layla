/**
 * components/manual.js — the operating manual: what Layla keeps in mind about how you work (BL-236, /manual).
 * The notes go into her prompts, so this is where to read, add and remove them. ⌘K → "How you work".
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const CATEGORIES = { habit: 'habit', workflow: 'workflow', preference: 'preference', comm_style: 'how to talk to me', tool: 'tools', other: 'other' };
const _panel = createOverlay({ id: 'operating-manual', title: 'How you work', i18nKey: 'nav.manual', icon: '☰', onLoad: _load });

async function _load(body) {
  const [d, m] = await Promise.all([api('GET', '/manual/notes'), api('GET', '/manual/summary?max_chars=1200')]);
  body.innerHTML =
    '<div class="mac-item"><div class="mac-name">What Layla is told</div><div class="mac-desc">' +
      (esc(m.summary) || 'Nothing yet. Add a note below, or take the intake quiz.') + '</div></div>' +
    (d.notes || []).map((n) =>
      '<div class="mac-item" data-note="' + esc(n.id) + '"><div class="mac-head"><span>' + esc(n.text) + '</span>' +
        '<span class="mac-runs mac-run">' + esc(CATEGORIES[n.category] || n.category) + '</span>' +
        '<button type="button" class="mac-del" title="Delete note" aria-label="Delete note">✕</button></div></div>').join('') +
    '<form class="mac-item"><div class="mac-params">' +
      '<label class="mac-param"><span>Note</span><input name="text" required maxlength="400" placeholder="I prefer short answers"></label>' +
      '<label class="mac-param"><span>About</span><select name="category">' +
        (d.categories || []).map((c) => '<option value="' + esc(c) + '">' + esc(CATEGORIES[c] || c) + '</option>').join('') + '</select></label>' +
      '<button type="submit" class="setup-btn">Add note</button></div><div class="sysdiag-err" role="status"></div></form>';
  const form = body.querySelector('form');
  const run = (p) => p.then(() => _panel.load()).catch((e) => { form.querySelector('.sysdiag-err').textContent = e.message; });
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    run(api('POST', '/manual/notes', { text: form.elements.text.value.trim(), category: form.elements.category.value }));
  });
  body.querySelectorAll('[data-note]').forEach((row) => row.querySelector('.mac-del')
    .addEventListener('click', () => run(api('DELETE', '/manual/notes/' + encodeURIComponent(row.dataset.note)))));
}

export function openManual() { _panel.show(); }
export function closeManual() { _panel.hide(); }
