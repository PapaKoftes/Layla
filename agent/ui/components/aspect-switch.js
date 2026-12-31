/**
 * components/aspect-switch.js — switch aspects on and off while Layla runs (/aspects). ⌘K → "Aspects on / off".
 */
import { refreshCustomAspects } from './aspect.js';
import { api, createOverlay, esc } from './overlay-shell.js';

const _panel = createOverlay({ id: 'aspect-switch', title: 'Aspects on / off', i18nKey: 'nav.aspect_switch', icon: '◐', onLoad: _load });

async function _load(body) {
  const d = await api('GET', '/aspects');
  body.innerHTML =
    '<div class="sysdiag-muted">An aspect that is off takes no questions and joins no council. Her memories stay.</div>' +
    d.aspects.map((a) => '<label class="mac-item mac-head"><input type="checkbox" value="' + esc(a.id) + '"' + (a.enabled ? ' checked' : '') + '>' +
      '<span class="mac-name">' + esc(a.name) + '</span><span class="mac-desc">' + esc(a.role) + '</span></label>').join('') +
    '<div class="sysdiag-err" role="status"></div>';
  body.querySelectorAll('input').forEach((box) => box.addEventListener('change', () => {
    api('PUT', '/aspects/' + encodeURIComponent(box.value) + '/enabled', { enabled: box.checked })
      .then(() => refreshCustomAspects())
      .catch((e) => { box.checked = !box.checked; body.querySelector('.sysdiag-err').textContent = 'Not changed: ' + e.message; });
  }));
}

export function openAspectSwitch() { _panel.show(); }
export function closeAspectSwitch() { _panel.hide(); }
