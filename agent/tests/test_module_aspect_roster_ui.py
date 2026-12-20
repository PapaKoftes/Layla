"""A built-in aspect the static UI seed does not list (a 7th, or one dropped into personalities/) must still
reach the bar, @mention and resolver — from /character/aspects at runtime, with no frontend edit.

Runs the real aspect.js in Node against the stub DOM from test_custom_aspect_roster_ui (not a text grep).
Make mergeModuleAspects a no-op, or drop the /character/aspects fetch from refreshCustomAspects, and this fails.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_custom_aspect_roster_ui import _HARNESS as _BASE

UI = Path(__file__).resolve().parent.parent / "ui"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

_ASSERTS = r"""
// ── assertions ──────────────────────────────────────────────────────────────
let failed = 0;
function check(name, cond) { if (cond) { console.log('  ok  ' + name); } else { failed++; console.error('  XX  ' + name); } }

const PROFILES = {
  morrigan: { ok: true, aspect_id: 'morrigan', name: 'Morrigan', symbol: '⚔', tagline: 'x', color_primary: '#8b0000' },
  brigid: { ok: true, aspect_id: 'brigid', name: 'Brigid', symbol: '⚒', fn: 'Fabrication',
            tagline: 'Fabrication Authority', color_primary: '#b8860b' },
};
const SABLE = { id: 'sable', name: 'Sable', symbol: '☾', base_aspect: 'nyx', custom: true };
let CUSTOM_FAIL = false;
// The backend sends every aspect that is switched on.
['nyx', 'echo', 'eris', 'cassandra', 'lilith'].forEach(id => { PROFILES[id] = { ok: true, aspect_id: id, name: id }; });
globalThis.fetch = (u) => {
  const s = String(u || '');
  if (s.indexOf('/character/custom-aspects') >= 0) {
    if (CUSTOM_FAIL) return Promise.reject(new Error('down'));
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ ok: true, custom: [SABLE] }) });
  }
  if (s.indexOf('/character/aspects') >= 0) return Promise.resolve({ ok: true, json: () => Promise.resolve(PROFILES) });
  return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
};

const aspect = await import(url('components/aspect.js'));
const { ASPECTS } = aspect;
globalThis.ASPECTS = ASPECTS;
const seed = aspect.BUILTIN_ASPECT_IDS.length;

await aspect.initAspectRoster();
const ids = ASPECTS.map(a => a.id);
check('module aspect joins the roster', ids.indexOf('brigid') >= 0);
check('seed first, then module, then custom', ids.indexOf('brigid') === seed && ids.indexOf('sable') === seed + 1);
check('seed aspect is not duplicated as a module', ids.filter(i => i === 'morrigan').length === 1);
const b = aspect.resolveAspectRef('@Brigid') || {};
check('@mention resolves it by name', b.id === 'brigid' && b.sym === '⚒' && b.fn === 'Fabrication');
check('it counts as built-in (custom aspects cannot shadow it)', aspect.isBuiltinAspect('brigid'));
check('the bar renders its button', !!sidebar.querySelectorAll('[data-custom-aspect]').find(e => e.id === 'aspect-opt-brigid'));

CUSTOM_FAIL = true;
aspect.mergeCustomAspects([]);
await aspect.initAspectRoster();
check('module aspects survive a failed custom-aspects fetch', ASPECTS.some(a => a.id === 'brigid'));

CUSTOM_FAIL = false;
delete PROFILES.nyx;
await aspect.initAspectRoster();
check('an aspect the backend leaves out is gone', !ASPECTS.some(a => a.id === 'nyx') && ASPECTS.some(a => a.id === 'sable'));
PROFILES.nyx = { ok: true, aspect_id: 'nyx', name: 'Nyx' };
await aspect.initAspectRoster();
check('and returns when it is sent again', ASPECTS.filter(a => a.id === 'nyx').length === 1);

if (failed) { console.error(failed + ' assertion(s) failed'); process.exit(1); }
console.log('all assertions passed');
"""


def test_module_aspect_reaches_the_ui(tmp_path):
    head = _BASE[: _BASE.index("// ── assertions")]
    assert "globalThis.document" in head, "PROBE BROKEN: base harness shape changed"
    script = tmp_path / "module_aspect_roster.mjs"
    script.write_text(head + _ASSERTS, encoding="utf-8")
    proc = subprocess.run(["node", str(script), str(UI)], cwd=str(UI), capture_output=True, text=True, timeout=120)
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode == 0 and "all assertions passed" in (proc.stdout or ""), out
