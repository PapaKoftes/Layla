/**
 * components/goals.js — long-term goals: progress, notes, done / pause / drop (BL-240, /goals). ⌘K → "Goals".
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const STATES = { complete: 'complete', near_done: 'nearly done', stalled: 'stalled', on_track: 'on track' };
const _panel = createOverlay({ id: 'goals', title: 'Goals', i18nKey: 'nav.goals', icon: '⌖', onLoad: _load });

function _goalHtml(g, hint) {
  return '<form class="mac-item" data-goal="' + esc(g.id) + '">' +
    '<div class="mac-head"><span class="mac-name">' + esc(g.title) + '</span>' +
      '<span class="mac-runs mac-run">' + Math.round(g.progress_pct) + '% · ' + esc(STATES[g.status] || g.status) + '</span></div>' +
    '<div class="mac-desc">' + esc(g.last_note ? 'Last note: ' + g.last_note : hint || 'No progress noted yet.') + '</div>' +
    '<div class="mac-params">' +
      '<label class="mac-param"><span>Progress %</span><input name="pct" type="number" min="0" max="100" required value="' + Math.round(g.progress_pct) + '"></label>' +
      '<label class="mac-param"><span>Note</span><input name="note" maxlength="500" placeholder="what moved"></label>' +
      '<button type="submit" class="setup-btn">Update</button>' +
      '<button type="button" class="setup-btn" data-status="done">Done</button>' +
      '<button type="button" class="setup-btn" data-status="paused">Pause</button>' +
      '<button type="button" class="setup-btn" data-status="dropped">Drop</button></div></form>';
}

async function _load(body) {
  const [d, s] = await Promise.all([api('GET', '/goals'), api('GET', '/goals/suggestions')]);
  const hints = Object.fromEntries(s.suggestions.map((x) => [x.goal_id, x.suggestion]));
  body.innerHTML =
    (d.goals.map((g) => _goalHtml(g, hints[g.id])).join('') || '<div class="sysdiag-muted">No active goals. Add what you are working toward.</div>') +
    d.paused.map((g) => '<div class="mac-item" data-goal="' + esc(g.id) + '"><div class="mac-head"><span class="mac-name">' + esc(g.title) + '</span>' +
      '<span class="mac-runs mac-run">paused</span><button type="button" class="setup-btn" data-status="active">Resume</button></div></div>').join('') +
    '<form class="mac-item goal-new"><div class="mac-params">' +
      '<label class="mac-param"><span>New goal</span><input name="title" required maxlength="200" placeholder="Finish the workshop shelf"></label>' +
      '<label class="mac-param"><span>Details (optional)</span><input name="description" maxlength="1000"></label>' +
      '<button type="submit" class="setup-btn">Add goal</button></div></form><div class="sysdiag-err goal-msg" role="status"></div>';
  const run = (p) => p.then(() => _panel.load()).catch((e) => { body.querySelector('.goal-msg').textContent = 'Not saved: ' + e.message; });
  const add = body.querySelector('.goal-new');
  add.addEventListener('submit', (e) => {
    e.preventDefault();
    run(api('POST', '/goals', { title: add.elements.title.value.trim(), description: add.elements.description.value.trim() }));
  });
  body.querySelectorAll('[data-goal]').forEach((row) => {
    const url = '/goals/' + encodeURIComponent(row.dataset.goal);
    row.addEventListener('submit', (e) => {
      e.preventDefault();
      run(api('POST', url + '/progress', { progress_pct: Number(row.elements.pct.value), note: row.elements.note.value.trim() }));
    });
    row.querySelectorAll('[data-status]').forEach((b) => b.addEventListener('click', () => {
      if (b.dataset.status === 'dropped' && !window.confirm('Drop this goal?')) return;
      run(api('POST', url + '/status', { status: b.dataset.status }));
    }));
  });
}

export function openGoals() { _panel.show(); }
export function closeGoals() { _panel.hide(); }
