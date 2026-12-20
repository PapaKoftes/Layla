/**
 * components/plugins.js — installed plugins: switch one on or off, pick up changes without a restart (/plugins). ⌘K → "Plugins".
 */
import { api, createOverlay, esc } from './overlay-shell.js';

const _panel = createOverlay({ id: 'plugins', title: 'Plugins', i18nKey: 'nav.plugins', icon: '⧉', onLoad: _load });

async function _load(body, state) {
  const d = state || await api('GET', '/plugins');
  body.innerHTML =
    (d.plugins.map((p) => '<label class="mac-item mac-head"><input type="checkbox" value="' + esc(p.id) + '"' + (p.enabled ? ' checked' : '') + '>' +
      '<span class="mac-name">' + esc(p.name) + '</span><span class="mac-desc">' + esc([p.version, p.description].filter(Boolean).join(' · ')) + '</span></label>').join('') ||
      '<div class="sysdiag-muted">No plugins installed. Put one in the plugins folder and press Reload plugins.</div>') +
    (d.code_allowed ? '' : '<div class="sysdiag-muted">Plugins may not run code (Settings: Allow plugin code execution), so only their skills are used.</div>') +
    d.errors.map((e) => '<div class="sysdiag-err">' + esc(e) + '</div>').join('') +
    '<button type="button" class="setup-btn plug-reload">Reload plugins</button><div class="sysdiag-err plug-msg" role="status"></div>';
  const run = (p) => p.then((next) => _load(body, next))
    .catch((e) => _load(body).then(() => { body.querySelector('.plug-msg').textContent = 'Not changed: ' + e.message; }));
  body.querySelector('.plug-reload').addEventListener('click', () => run(api('POST', '/plugins/reload')));
  body.querySelectorAll('input').forEach((box) => box.addEventListener('change', () =>
    run(api('PUT', '/plugins/' + encodeURIComponent(box.value) + '/enabled', { enabled: box.checked }))));
}

export function openPlugins() { _panel.show(); }
export function closePlugins() { _panel.hide(); }
