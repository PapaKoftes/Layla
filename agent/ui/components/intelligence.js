/**
 * components/intelligence.js — "Intelligence" overlay.
 *
 * Surfaces the flagship intelligence-tier backends that had NO UI door: mood (/mood),
 * goals (/goals), world model (/world), timeline (/timeline), decisions (/decisions), and
 * learned skills (/skills/learned, forget one), search in past decisions. Reuses the overlay shell + sysdiag tokens.
 * ⌘K → "Intelligence".
 */

import { api } from './overlay-shell.js';

let _root = null;
let _open = false;

// i18n: window.t is installed by ui/core/i18n.js init. Fall back to the key's default if it isn't
// ready yet (never render "undefined"). Panel bodies use this so a Spanish user gets Spanish content,
// not just Spanish chrome. Keys live under intel.* in ui/locales/*.json.
function T(key, fallback, params) {
  try { if (window.t) { const v = window.t(key, params); if (v && v !== key) return v; } } catch (_) {}
  let s = fallback;
  if (params) for (const k in params) s = s.replace("{" + k + "}", params[k]);
  return s;
}

function _esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}
async function _get(url) {
  try { return await (await fetch(url, { headers: { Accept: "application/json" } })).json(); }
  catch (_) { return null; }
}
function _rel(iso) {
  const t = Date.parse(String(iso || "").replace(" ", "T"));
  if (!t) return "";
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 3600) return T("intel.rel.m", "{n}m ago", { n: Math.floor(s / 60) });
  if (s < 86400) return T("intel.rel.h", "{n}h ago", { n: Math.floor(s / 3600) });
  return T("intel.rel.d", "{n}d ago", { n: Math.floor(s / 86400) });
}

const _attr = (s) => _esc(s).replace(/"/g, "&quot;");
function _decisionRows(ds) {
  return ds.slice(0, 8).map((d) => '<div style="margin-bottom:2px">• ' + _esc([d.goal, d.chosen_name || d.chosen].filter(Boolean).join(" → ")) + "</div>").join("") ||
    '<div class="sysdiag-muted">' + _esc(T("intel.decisions.none", "No match.")) + "</div>";
}
function _wire(body, decisions) {
  body.querySelectorAll("[data-forget]").forEach((b) => b.addEventListener("click", () => {
    if (!window.confirm(T("intel.skills.forget", "Forget") + ": " + b.dataset.forget + "?")) return;
    api("DELETE", "/skills/learned/" + encodeURIComponent(b.dataset.forget)).then(_load).catch((e) => { b.textContent = e.message; });
  }));
  const q = body.querySelector(".intel-dsearch");
  if (q) q.addEventListener("input", async () => {
    const text = q.value.trim();
    const d = text ? await _get("/decisions/search?q=" + encodeURIComponent(text)) : { decisions };
    if (q.value.trim() === text) body.querySelector(".intel-dlist").innerHTML = _decisionRows((d && d.decisions) || []);
  });
}

function _card(title, sigil, bodyHtml) {
  return '<div style="border:1px solid var(--border);border-radius:5px;padding:9px 10px;background:var(--code-bg)">' +
    '<div style="font-size:0.62rem;text-transform:uppercase;letter-spacing:0.09em;color:var(--asp);margin-bottom:6px">' +
    _esc(sigil) + " " + _esc(title) + "</div>" + bodyHtml + "</div>";
}

// BL-386: Escape must work regardless of where focus sits. A listener on _root only fires when the
// keydown target is _root or a descendant; on first-run / just-opened, focus is on <body>, so a _root
// listener never receives it and the "esc" chip advertised an exit that never fired. Listen on
// document (capture), added on open and removed on close so it can never accumulate across opens.
function _onDocKeydown(e) {
  if (!_open) return;
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeIntelligence(); }
}

function _build() {
  if (_root) return;
  _root = document.createElement("div");
  _root.id = "intelligence";
  _root.className = "cmdp-backdrop sysdiag-backdrop";
  _root.setAttribute("role", "dialog");
  _root.setAttribute("aria-modal", "true");
  _root.setAttribute("aria-label", "Intelligence");
  _root.hidden = true;
  _root.innerHTML =
    '<div class="cmdp-panel sysdiag-panel" role="document" style="max-width:640px">' +
      '<div class="cmdp-search-row"><span class="cmdp-search-icon" aria-hidden="true">✦</span>' +
        '<span class="sysdiag-title">' + _esc(T("intel.title", "Intelligence")) + '</span>' +
        '<button type="button" class="sysdiag-refresh intel-refresh">' + _esc(T("intel.refresh", "refresh")) + '</button>' +
        '<kbd class="cmdp-esc">esc</kbd></div>' +
      '<div class="intel-body" style="padding:10px;display:grid;grid-template-columns:1fr 1fr;gap:8px;max-height:70vh;overflow-y:auto"></div>' +
    "</div>";
  document.body.appendChild(_root);
  _root.addEventListener("mousedown", (e) => { if (e.target === _root) closeIntelligence(); });
  _root.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); closeIntelligence(); } });
  // BL-386: the "esc" chip advertised an exit — make it actually dismiss (click + keyboard).
  const _escChip = _root.querySelector(".cmdp-esc");
  if (_escChip) {
    _escChip.setAttribute("role", "button");
    _escChip.setAttribute("tabindex", "0");
    _escChip.setAttribute("aria-label", "Close");
    _escChip.addEventListener("click", () => closeIntelligence());
    _escChip.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); closeIntelligence(); } });
  }
  _root.querySelector(".intel-refresh").addEventListener("click", _load);
}

async function _load() {
  const body = _root.querySelector(".intel-body");
  body.innerHTML = '<div class="sysdiag-muted" style="grid-column:1/-1">' + _esc(T("intel.loading", "loading…")) + "</div>";
  const [mood, goals, world, timeline, decisions, skills] = await Promise.all([
    _get("/mood"), _get("/goals"), _get("/world"), _get("/timeline"), _get("/decisions"), _get("/skills/learned"),
  ]);
  const cards = [];

  // Mood
  if (mood) {
    cards.push(_card(T("intel.card.mood", "Mood"), "◎",
      '<div style="font-size:0.8rem;color:var(--text)">' + _esc(mood.label || T("intel.mood.steady", "steady")) + "</div>" +
      '<div style="font-size:0.62rem;color:var(--text-dim);margin-top:3px">' + _esc(T("intel.mood.valence", "valence")) + " " + _esc((mood.valence || 0).toFixed ? mood.valence.toFixed(2) : mood.valence) +
      " · " + _esc(T("intel.mood.energy", "energy")) + " " + _esc((mood.energy || 0).toFixed ? mood.energy.toFixed(2) : mood.energy) + "</div>"));
  }

  // Goals
  if (goals) {
    const gs = goals.goals || [];
    const c = goals.counts || {};
    const body2 = gs.length
      ? gs.slice(0, 5).map((g) => '<div style="margin-bottom:2px">• ' + _esc(g.goal || g.title || g.description || g.text || "") +
          (g.progress_pct != null ? ' <span style="color:var(--text-dim)">(' + _esc(Math.round(g.progress_pct)) + "%)</span>" : "") + "</div>").join("")
      : '<div class="sysdiag-muted">' + _esc(T("intel.goals.empty", "No active goals. Tell Layla what you're working toward.")) + "</div>";
    cards.push(_card(T("intel.card.goals", "Goals"), "⌖", '<div style="font-size:0.7rem;color:var(--text)">' + body2 + "</div>" +
      (c.total ? '<div style="font-size:0.6rem;color:var(--text-dim);margin-top:4px">' + _esc(c.on_track || 0) + " " + _esc(T("intel.goals.ontrack", "on track")) + " · " + _esc(c.stalled || 0) + " " + _esc(T("intel.goals.stalled", "stalled")) + "</div>" : "")));
  }

  // World model
  if (world) {
    const cp = world.current_project || {};
    const idx = world.repo_index || {};
    const lines = [];
    if (cp.name) lines.push(_esc(T("intel.world.project", "Project:")) + " " + _esc(cp.name) + (cp.lifecycle_stage ? " [" + _esc(cp.lifecycle_stage) + "]" : ""));
    if (idx.files) lines.push(_esc(idx.files) + " " + _esc(T("intel.world.files", "files")) + " · " + _esc(idx.symbols || 0) + " " + _esc(T("intel.world.symbols", "symbols")));
    if ((world.projects || []).length) lines.push(_esc(world.projects.length) + " " + _esc(T("intel.world.known", "known project(s)")));
    cards.push(_card(T("intel.card.world", "World model"), "⊛",
      '<div style="font-size:0.7rem;color:var(--text)">' + (lines.length ? lines.join("<br>") : '<span class="sysdiag-muted">' + _esc(T("intel.world.empty", "No project set. Point Layla at a workspace.")) + "</span>") + "</div>"));
  }

  // Timeline
  if (timeline) {
    const ev = timeline.events || [];
    const body2 = ev.length
      ? ev.slice(0, 6).map((e) => '<div style="margin-bottom:3px"><span style="color:var(--asp-cassandra,var(--asp));font-size:0.6rem">' +
          _esc(_rel(e.timestamp || e.created_at)) + "</span> " + _esc(e.content || e.description || e.summary || "") + "</div>").join("")
      : '<div class="sysdiag-muted">' + _esc(T("intel.timeline.empty", "Nothing yet — milestones and events show here as you work together.")) + "</div>";
    cards.push(_card(T("intel.card.timeline", "Timeline"), "⧗", '<div style="font-size:0.68rem;color:var(--text)">' + body2 + "</div>"));
  }

  // Decisions
  if (decisions) {
    const ds = decisions.decisions || [];
    const body2 = ds.length
      ? '<input type="search" class="settings-select intel-dsearch" style="width:100%;margin-bottom:4px" placeholder="' + _attr(T("intel.decisions.search", "Search decisions")) +
        '" aria-label="' + _attr(T("intel.decisions.search", "Search decisions")) + '"><div class="intel-dlist">' + _decisionRows(ds) + "</div>"
      : '<div class="sysdiag-muted">' + _esc(T("intel.decisions.empty", "No recorded decisions yet.")) + "</div>";
    cards.push(_card(T("intel.card.decisions", "Decisions"), "⚖", '<div style="font-size:0.68rem;color:var(--text)">' + body2 + "</div>"));
  }

  // Learned skills
  if (skills) {
    const sk = skills.skills || [];
    const body2 = sk.length
      ? sk.map((s) => '<div style="margin-bottom:2px">• ' + _esc(s.name || "") +
          (s.step_count ? ' <span style="color:var(--text-dim)">(' + _esc(s.step_count) + " " + _esc(T("intel.skills.steps", "steps")) + ")</span>" : "") +
          ' <button type="button" class="setup-btn" data-forget="' + _attr(s.name || "") + '">' + _esc(T("intel.skills.forget", "Forget")) + "</button></div>").join("")
      : '<div class="sysdiag-muted">' + _esc(T("intel.skills.empty", "Layla learns reusable skills from finished multi-step tasks — none yet.")) + "</div>";
    cards.push(_card(T("intel.card.skills", "Learned skills"), "⚔", '<div style="font-size:0.68rem;color:var(--text)">' + body2 + "</div>"));
  }

  body.innerHTML = cards.length ? cards.join("") : '<div class="sysdiag-muted" style="grid-column:1/-1">' + _esc(T("intel.nothing_loaded", "Nothing loaded.")) + "</div>";
  _wire(body, (decisions && decisions.decisions) || []);
}

export function openIntelligence() {
  _build();
  _root.hidden = false;
  _open = true;
  document.addEventListener("keydown", _onDocKeydown, true); // BL-386: authoritative Escape (document-level)
  _load();
}

export function closeIntelligence() {
  if (_root) _root.hidden = true;
  _open = false;
  document.removeEventListener("keydown", _onDocKeydown, true); // BL-386: no listener leak across opens
}

export function toggleIntelligence() {
  if (_open) closeIntelligence(); else openIntelligence();
}
