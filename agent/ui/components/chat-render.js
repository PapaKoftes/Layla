/**
 * components/chat-render.js — Chat rendering, typing indicators, streaming UI,
 * message display, and stream statistics.
 *
 * Converted from js/layla-chat-render.js (IIFE -> ES module).
 * Depends on: services/utils.js (escapeHtml, showToast, sanitizeHtml, cleanLaylaText)
 *             components/aspect.js (facetMetaFromNameOrId, formatLaylaLabelHtml)
 *
 * Heavy cross-module deps resolved at call-time via window.* guards:
 *   fetchWithTimeout, toggleSendButton (self-ref via window for retryLastMessage),
 *   executePlan, refreshApprovals, LaylaUI, hljs, marked
 */

import { escapeHtml, showToast, sanitizeHtml, cleanLaylaText } from '../services/utils.js';
import { facetMetaFromNameOrId, formatLaylaLabelHtml } from '../components/aspect.js';

// ── UX state labels ───────────────────────────────────────────────────────────
export const UX_STATE_LABELS = {
  connecting: 'Connecting',
  loading_model: 'Loading model… (first message can take a bit)',
  waiting_first_token: 'Waiting for first token',
  streaming: 'Streaming response',
  tool_running: 'Running tool',
  verifying: 'Verifying',
  thinking: 'Thinking',
  multi_agent: 'Coordinating sub-agents…',
  stalled: 'Stalled',
  retry_hint: 'Retry suggested',
  changing_approach: 'Changing approach',
  reframing_objective: 'Reframing objective',
  preparing_reply: 'Preparing reply…',
  still_working: 'Still working…',
  approaching_context_limit: 'Context ~70%+ full',
  context_critical: 'Context critical — compact',
};

// ── Stream phase notification ─────────────────────────────────────────────────
export function laylaNotifyStreamPhase(row, uxKey) {
  try {
    if (window.LaylaUI && typeof window.LaylaUI.syncStreamRowPhase === 'function')
      window.LaylaUI.syncStreamRowPhase(row, uxKey);
  } catch (_) {}
}

// ── UI timeouts from health endpoint ──────────────────────────────────────────
/** The operator's ui_theme_preset, for a browser in which no theme has been picked yet. */
function _applyThemePreset(d) {
  try {
    var preset = String((d.effective_limits || {}).ui_theme_preset || '').toLowerCase();
    if (preset === 'gothic') preset = 'dark';
    if (preset && !localStorage.getItem('layla_theme') && window.laylaApplyTheme) window.laylaApplyTheme(preset);
  } catch (_e) { console.debug('theme preset:', _e); }
}

export function laylaApplyUiTimeoutsFromHealth(d) {
  if (!d) return;
  _applyThemePreset(d);
  try {
    var lim = d.effective_limits || {};
    var ec = d.effective_config || {};
    var streamSec = Number(lim.ui_agent_stream_timeout_seconds != null ? lim.ui_agent_stream_timeout_seconds : ec.ui_agent_stream_timeout_seconds);
    var jsonSec = Number(lim.ui_agent_json_timeout_seconds != null ? lim.ui_agent_json_timeout_seconds : ec.ui_agent_json_timeout_seconds);
    var stalledOverride = Number(lim.ui_stalled_silence_ms != null ? lim.ui_stalled_silence_ms : ec.ui_stalled_silence_ms);
    window.__laylaUiTimeouts = {
      streamMs: Number.isFinite(streamSec) && streamSec > 0 ? Math.round(streamSec * 1000) : 900000,
      jsonMs: Number.isFinite(jsonSec) && jsonSec > 0 ? Math.round(jsonSec * 1000) : 720000,
      stalledMs: Number.isFinite(stalledOverride) && stalledOverride > 0 ? Math.round(stalledOverride) : 0,
      maxRuntimeSeconds: Number(lim.max_runtime_seconds) > 0 ? Number(lim.max_runtime_seconds) : 900,
      performanceMode: String(lim.performance_mode || ec.performance_mode || 'auto').toLowerCase(),
    };
  } catch (_) {}
}

export function laylaAgentStreamTimeoutMs() {
  var t = window.__laylaUiTimeouts;
  return t && t.streamMs > 0 ? t.streamMs : 900000;
}

export function laylaAgentJsonTimeoutMs() {
  var t = window.__laylaUiTimeouts;
  return t && t.jsonMs > 0 ? t.jsonMs : 720000;
}

export function laylaStalledSilenceMs() {
  var t = window.__laylaUiTimeouts || {};
  if (t.stalledMs > 0) return t.stalledMs;
  var mrs = Number(t.maxRuntimeSeconds) > 0 ? Number(t.maxRuntimeSeconds) : 900;
  var pm = t.performanceMode || 'auto';
  var mult = pm === 'low' ? 2.5 : pm === 'mid' ? 1.65 : 1;
  return Math.min(240000, Math.max(38000, Math.round(mrs * 1000 * 0.42 * mult)));
}

// ── Header progress bar ───────────────────────────────────────────────────────
export function laylaHeaderProgressStart() {
  var row = document.getElementById('header-progress-row');
  var fill = document.getElementById('header-progress-fill');
  if (!row || !fill) return;
  row.style.display = 'block';
  row.classList.add('active', 'indeterminate');
  fill.style.width = '42%';
}

export function laylaHeaderProgressStop() {
  var row = document.getElementById('header-progress-row');
  var fill = document.getElementById('header-progress-fill');
  if (row) {
    row.classList.remove('active', 'indeterminate');
    row.style.display = 'none';
  }
  if (fill) fill.style.width = '0%';
}

// ── Operator trace log ────────────────────────────────────────────────────────
export function operatorTraceClear() {
  var b = document.getElementById('operator-trace-log');
  if (b) b.innerHTML = '';
}

export function operatorTraceLine(kind, text) {
  var b = document.getElementById('operator-trace-log');
  if (!b) return;
  var t = new Date().toISOString().slice(11, 19);
  var line = document.createElement('div');
  line.className = 'operator-trace-line';
  line.textContent = '[' + t + '] ' + kind + ': ' + String(text || '').replace(/\s+/g, ' ').slice(0, 800);
  b.appendChild(line);
  while (b.children.length > 80) b.removeChild(b.firstChild);
  b.scrollTop = b.scrollHeight;
}

// ── Stream stats dock ─────────────────────────────────────────────────────────
var _streamStatsActive = false;
var _streamStepCount = 0;
var _streamStartTs = 0;
var _streamElapsedTimer = null;

function _updateStreamStepEl() {
  var el = document.getElementById('stream-step-counter');
  if (el) el.textContent = 'step ' + _streamStepCount;
  var badge = document.getElementById('stream-step-badge');
  if (badge && _streamStepCount > 0) badge.textContent = '· ' + _streamStepCount + ' steps';
}

function _updateStreamElapsed() {
  if (!_streamStatsActive) return;
  var el = document.getElementById('stream-elapsed-counter');
  if (el) el.textContent = Math.round((Date.now() - _streamStartTs) / 1000) + 's';
}

export function laylaStreamStatsStart(modelName) {
  _streamStatsActive = true;
  _streamStepCount = 0;
  _streamStartTs = Date.now();
  var row = document.getElementById('stream-stats-row');
  if (row) row.style.display = 'flex';
  var badge = document.getElementById('stream-step-badge');
  if (badge) { badge.textContent = ''; badge.style.display = 'inline'; }
  var modelEl = document.getElementById('stream-model-badge');
  if (modelEl) modelEl.textContent = modelName ? '⬡ ' + modelName : '';
  _updateStreamStepEl();
  clearInterval(_streamElapsedTimer);
  _streamElapsedTimer = setInterval(_updateStreamElapsed, 1000);
}

export function laylaStreamStatsStep(label) {
  if (!_streamStatsActive) return;
  _streamStepCount++;
  _updateStreamStepEl();
  if (label) operatorTraceLine('step', label);
}

export function laylaStreamStatsChars(n) {
  if (!_streamStatsActive) return;
  var el = document.getElementById('stream-token-counter');
  if (el) el.textContent = n + ' chars';
}

export function laylaStreamStatsStop() {
  _streamStatsActive = false;
  clearInterval(_streamElapsedTimer);
  _streamElapsedTimer = null;
  var badge = document.getElementById('stream-step-badge');
  if (badge) badge.style.display = 'none';
  setTimeout(function () {
    var row = document.getElementById('stream-stats-row');
    if (row) row.style.display = 'none';
  }, 3000);
}

// ── Compose panel toggle ──────────────────────────────────────────────────────
export function toggleComposePanel(force) {
  var p = document.getElementById('compose-panel');
  if (!p) return;
  var on;
  if (force === true) on = true;
  else if (force === false) on = false;
  else on = !p.classList.contains('visible');
  p.classList.toggle('visible', on);
  try { localStorage.setItem('layla_compose_open', on ? '1' : '0'); } catch (_) {}
}

// ── Plan review UI buttons ────────────────────────────────────────────────────
export function laylaRunPlanFromElement(el) {
  if (!el) return;
  var ta = el.querySelector('.layla-plan-json');
  var goal = el.dataset.planGoal || '';
  if (!ta) return;
  var plan;
  try {
    plan = JSON.parse(ta.value);
  } catch (e) {
    showToast('Invalid JSON — fix the plan text');
    return;
  }
  if (!Array.isArray(plan)) {
    showToast('Plan must be a JSON array of steps');
    return;
  }
  if (typeof window.executePlan === 'function') window.executePlan(plan, goal);
}

export function laylaFormatPlanJson(btn) {
  var el = btn && btn.closest && btn.closest('.plan-review-msg');
  var ta = el && el.querySelector('.layla-plan-json');
  if (!ta) return;
  try {
    var p = JSON.parse(ta.value);
    ta.value = JSON.stringify(p, null, 2);
    showToast('Plan reformatted');
  } catch (e) {
    showToast('Invalid JSON');
  }
}

// ── Code block path guessing & approval ───────────────────────────────────────
export function _guessPathFromCodeBlock(text) {
  var lines = String(text || '').split(/\r?\n/).slice(0, 8);
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i];
    var m = line.match(/(?:file|path)\s*[:=]\s*[`'"]?([^\s`'")\]]+)/i);
    if (m && m[1]) return m[1].trim();
  }
  return '';
}

export async function _laylaApprovePendingForCodeBlock(codeText) {
  var fetchFn = (typeof window.fetchWithTimeout === 'function') ? window.fetchWithTimeout : fetch;
  var res = await fetchFn('/pending', {}, 8000);
  var data = await res.json().catch(function () { return {}; });
  var pending = Array.isArray(data.pending) ? data.pending : [];
  var todo = pending.filter(function (e) { return e && e.status === 'pending'; });
  if (!todo.length) {
    showToast('No pending approvals — use the Approvals panel');
    return;
  }
  // Resolve the pending write that ACTUALLY corresponds to this clicked block — by path hint OR by
  // content — instead of blind-approving todo[0]. A one-click "apply" that authorizes an unrelated
  // queued write (user reviewed block A, approved write B) is a consent mismatch; if nothing matches,
  // route to the Approvals panel so the user reviews the real diff.
  var hint = _guessPathFromCodeBlock(codeText);
  var _needle = String(codeText || '').trim();
  function _matchesBlock(e) {
    var args = (e && e.args) || {};
    var paths = [args.path, args.file, args.file_path, args.target_file].filter(function (x) { return x && String(x).trim(); }).map(function (x) { return String(x); });
    if (hint && paths.some(function (p) { return p === hint || p.endsWith(hint) || p.includes(hint); })) return true;
    var content = String(args.content || args.text || args.new_str || args.new_string || args.code || '').trim();
    if (content && _needle && (content.indexOf(_needle) !== -1 || _needle.indexOf(content) !== -1)) return true;
    return false;
  }
  var id = '';
  for (var i = 0; i < todo.length; i++) {
    if (_matchesBlock(todo[i])) { id = String(todo[i].id || ''); break; }
  }
  if (!id) {
    showToast('This code block doesn’t match a pending write — review it in the Approvals panel');
    try { if (typeof window.refreshApprovals === 'function') window.refreshApprovals(); } catch (_) {}
    return;
  }
  var r = await fetchFn('/approve', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: id }) }, 15000);
  var body = await r.json().catch(function () { return {}; });
  if (!r.ok || !body.ok) {
    showToast((body && body.error) ? String(body.error) : ('Approve failed: ' + r.status));
    return;
  }
  showToast('Applied');
  try { if (typeof window.refreshApprovals === 'function') window.refreshApprovals(); } catch (_) {}
}

export function _addApplyBtnToCodeBlock(wrap, codeEl) {
  if (!wrap || !codeEl) return;
  var applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'copy-btn';
  applyBtn.style.marginLeft = '4px';
  applyBtn.textContent = 'apply';
  applyBtn.title = 'Approve matching pending tool call (see Approvals panel for diff)';
  applyBtn.onclick = function (ev) {
    ev.stopPropagation();
    var txt = (codeEl.innerText || codeEl.textContent || '').trim();
    _laylaApprovePendingForCodeBlock(txt).catch(function (e) {
      showToast(String((e && e.message) || e));
    });
  };
  wrap.appendChild(applyBtn);
}

// Enhance every <pre> code block inside a rendered markdown container: syntax highlight +
// a "copy" button (ChatGPT-style) + an "apply-to-file" button. Idempotent — the streaming
// path re-renders the bubble on each token, so this skips blocks already wrapped.
export function enhanceCodeBlocks(mdEl) {
  if (!mdEl || !mdEl.querySelectorAll) return;
  mdEl.querySelectorAll('pre').forEach(function (pre) {
    if (pre.parentNode && pre.parentNode.classList && pre.parentNode.classList.contains('code-wrap')) return;
    var code = pre.querySelector('code');
    if (code && window.hljs) { try { window.hljs.highlightElement(code); } catch (_e) { /* highlight is best-effort */ } }
    var wrap = document.createElement('div');
    wrap.className = 'code-wrap';
    pre.parentNode.insertBefore(wrap, pre);
    wrap.appendChild(pre);
    var copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'copy-btn';
    copyBtn.textContent = 'copy';
    copyBtn.setAttribute('aria-label', 'Copy code');
    copyBtn.onclick = function () {
      var clipText = code ? code.innerText : pre.innerText;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(clipText).then(function () {
          copyBtn.textContent = 'copied';
          copyBtn.classList.add('copied');
          setTimeout(function () { copyBtn.textContent = 'copy'; copyBtn.classList.remove('copied'); }, 1800);
        });
      }
    };
    wrap.appendChild(copyBtn);
    if (code) _addApplyBtnToCodeBlock(wrap, code);
  });
}

// ── Empty state ───────────────────────────────────────────────────────────────
export function hideEmpty() {
  var e = document.getElementById('chat-empty');
  if (e) e.style.display = 'none';
}

export function renderPromptTilesAndEmptyState() {
  var isFirstRun = false;
  try { isFirstRun = !localStorage.getItem('layla_onboarded'); } catch (_) {}

  var welcomeBlock = '';
  if (isFirstRun) {
    welcomeBlock =
      '<div style="max-width:480px;text-align:left;margin:0 auto 16px;padding:14px 16px;border:1px solid var(--border);border-radius:6px;background:rgba(0,0,0,0.25)">' +
        '<div style="font-family:\'Cinzel\',serif;font-size:0.9rem;color:var(--asp);letter-spacing:0.12em;margin-bottom:8px">Welcome to Layla</div>' +
        '<div style="font-size:0.74rem;color:var(--text);line-height:1.6">' +
          'Layla is a multi-aspect AI agent with persistent memory. She grows with you.' +
        '</div>' +
        '<div style="margin-top:10px;display:flex;flex-direction:column;gap:6px;font-size:0.68rem;color:var(--text-dim);line-height:1.45">' +
          '<div><strong style="color:var(--asp-morrigan)">6 Voices</strong> — Switch between Morrigan (code), Nyx (research), Echo (empathy), Eris (creativity), Cassandra (critique), Lilith (safety) in the left panel.</div>' +
          '<div><strong style="color:var(--asp-nyx)">Persistent Memory</strong> — She remembers conversations, learns from interactions, and improves over time. Browse in Library tab.</div>' +
          '<div><strong style="color:var(--asp-echo)">Deliberation</strong> — For complex questions, multiple aspects can debate and synthesize a response. Set mode in Settings.</div>' +
          '<div><strong style="color:var(--asp-eris)">Tools</strong> — File operations, code execution, web search, research missions. Enable in Settings &rarr; Permissions.</div>' +
          '<div><strong style="color:var(--asp-cassandra)">Keyboard</strong> — Enter to send, Shift+Enter for newline, Ctrl+K for commands, Ctrl+F to search chats, Ctrl+/ for shortcuts.</div>' +
        '</div>' +
        '<button type="button" onclick="try{localStorage.setItem(\'layla_onboarded\',\'1\');this.parentNode.style.display=\'none\';}catch(_){}" style="margin-top:10px;padding:6px 16px;font-size:0.7rem;background:var(--asp-mid);border:1px solid var(--asp);color:var(--text);border-radius:4px;cursor:pointer;font-family:\'JetBrains Mono\',monospace">Got it</button>' +
      '</div>';
  }

  return '<div class="sigil">∴</div><div class="hint">she is waiting</div>' +
    welcomeBlock +
    // A balanced starting set (companion + capable assistant, not an IDE): six tiles instead of the
    // old eight (four of which were coding). Monochrome sigils only — the mixed 🔬🔧🧪 emoji clashed
    // with the app's glyph language.
    '<div class="prompt-tiles" id="prompt-tiles">' +
      '<button class="prompt-tile" onclick="fillPrompt(\'Explain how \')"><span class="tile-icon">✦</span><span class="tile-text">Explain something</span></button>' +
      '<button class="prompt-tile" onclick="fillPrompt(\'I want to talk through \')"><span class="tile-icon">◍</span><span class="tile-text">Talk it through</span></button>' +
      '<button class="prompt-tile" onclick="fillPrompt(\'Research and summarize: \')"><span class="tile-icon">◈</span><span class="tile-text">Research a topic</span></button>' +
      '<button class="prompt-tile" onclick="fillPrompt(\'Write code to \')"><span class="tile-icon">⚔</span><span class="tile-text">Write or fix code</span></button>' +
      '<button class="prompt-tile" onclick="fillPrompt(\'Summarize this: \')"><span class="tile-icon">◎</span><span class="tile-text">Summarize text</span></button>' +
      '<button class="prompt-tile" onclick="fillPrompt(\'Help me plan \')"><span class="tile-icon">⊛</span><span class="tile-text">Plan something</span></button>' +
    '</div>' +
    '<div class="try-this-chips" style="margin-top:16px;display:flex;flex-wrap:wrap;gap:8px;justify-content:center">' +
      '<button class="try-this-chip" onclick="fillPrompt(\'Explain a tricky idea in simple terms\')" style="padding:6px 12px;font-size:0.75rem;background:var(--asp-mid);border:1px solid var(--asp);color:var(--text);border-radius:4px;cursor:pointer">Explain a tricky idea simply</button>' +
      '<button class="try-this-chip" onclick="fillPrompt(\'Help me write a message to \')" style="padding:6px 12px;font-size:0.75rem;background:var(--asp-mid);border:1px solid var(--asp);color:var(--text);border-radius:4px;cursor:pointer">Help me write a message</button>' +
    '</div>' +
    '<div id="layla-capabilities-ref" style="margin-top:18px;max-width:520px;text-align:left">' +
      '<details style="font-size:0.66rem;color:var(--text-dim)">' +
        '<summary style="cursor:pointer;color:var(--asp);letter-spacing:0.08em;font-size:0.62rem;text-transform:uppercase;font-family:\'Cinzel\',serif;list-style:none">What can Layla do?</summary>' +
        '<div style="margin-top:8px;display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;line-height:1.45">' +
          '<div>Write, refactor, and debug code</div>' +
          '<div>Research topics with web search</div>' +
          '<div>Read, create, and edit files</div>' +
          '<div>Execute shell commands (with approval)</div>' +
          '<div>Multi-aspect deliberation on decisions</div>' +
          '<div>Persistent memory across sessions</div>' +
          '<div>Knowledge base with semantic search</div>' +
          '<div>Plan and execute multi-step tasks</div>' +
          // "Voice input/output (STT + TTS)" was here — a lie on a default install: faster-whisper /
          // kokoro-onnx / pyttsx3 are not present, /voice/speak returns 503, and the Speak toggle is
          // already disabled-and-labelled for exactly this reason. /health/deps reports voice_stt:missing,
          // voice_tts:missing. It is a static string with no availability check, so it cannot be made
          // honest by gating — the honest version simply does not promise it.
          '<div>Export chats, memory, and system state</div>' +
          '<div>Discord bot integration</div>' +
        '</div>' +
      '</details>' +
    '</div>';
}

// ── Reasoning tree summary ────────────────────────────────────────────────────
export function _renderReasoningTreeSummary(container, summary) {
  if (!summary || !Array.isArray(summary.nodes) || summary.nodes.length === 0) return;
  var wrap = document.createElement('details');
  wrap.className = 'tool-trace';
  var mode = summary.reasoning_mode ? (' • ' + summary.reasoning_mode) : '';
  wrap.innerHTML = '<summary>Reasoning summary (' + summary.nodes.length + mode + ')</summary>';
  var body = document.createElement('div');
  body.className = 'tool-trace-content';
  var lines = [];
  if (summary.goal) lines.push('Goal: ' + summary.goal);
  summary.nodes.forEach(function (n, i) {
    lines.push((i + 1) + '. [' + (n.phase || 'step') + '] ' + (n.action || 'reason') + ' -> ' + (n.outcome_summary || 'ok'));
  });
  if (summary.final_summary) lines.push('Final: ' + summary.final_summary);
  body.textContent = lines.join('\n');
  wrap.appendChild(body);
  container.appendChild(wrap);
}

// ── Answer-quality (honesty / confidence) indicator ───────────────────────────
// Layla self-assesses every answer (groundedness / cite-or-abstain + a confidence score) and
// attaches the result at state.answer_quality. Surface it ONLY when it signals uncertainty —
// unverified claims, an abstain, or a low confidence score. On a confident answer this renders
// nothing, so it is invisible on the normal happy path. Absent metadata → behaves as before.
export function _renderAnswerQuality(container, aq) {
  if (!container || !aq || typeof aq !== 'object') return;
  var grounding = (aq.grounding && typeof aq.grounding === 'object') ? aq.grounding : {};
  var mode = grounding.mode || (grounding.enabled ? 'flag' : 'off');
  if (mode === 'off') return;
  var unsupported = Array.isArray(grounding.unsupported) ? grounding.unsupported : [];
  var abstain = (aq.abstain === true) || (grounding.abstain === true);
  var confidence = (typeof aq.confidence === 'number') ? aq.confidence : 1;
  // Uncertainty gate — mirrors the backend's own signal. If none of these trip, say nothing.
  if (!(unsupported.length > 0 || abstain || confidence < 0.6)) return;
  // Idempotent: the streaming path re-renders the bubble as tokens arrive, so skip if already shown.
  if (container.querySelector('.answer-quality')) return;

  if (unsupported.length > 0) {
    // Expandable list of the claim texts she couldn't verify (real text + <details> = accessible tooltip).
    var det = document.createElement('details');
    det.className = 'tool-trace answer-quality';
    var sum = document.createElement('summary');
    sum.textContent = '⚠ couldn’t verify ' + unsupported.length + ' claim' + (unsupported.length === 1 ? '' : 's') + ' against what I know';
    det.appendChild(sum);
    var body = document.createElement('div');
    body.className = 'tool-trace-content';
    body.textContent = unsupported.map(function (u, i) {
      var claim = (u && u.claim != null) ? String(u.claim) : String(u || '');
      return (i + 1) + '. ' + claim;
    }).join('\n');
    det.appendChild(body);
    container.appendChild(det);
    return;
  }

  var line = document.createElement('div');
  line.className = 'memory-attribution answer-quality';
  if (abstain) {
    line.textContent = '⚠ low confidence — treat as a guess';
    line.title = 'Layla flagged this answer as uncertain.';
  } else {
    line.textContent = 'confidence ~' + Math.round(confidence * 100) + '%';
    line.title = 'Layla’s self-assessed confidence in this answer.';
  }
  container.appendChild(line);
}

// ── Remember a Layla bubble as a learning ─────────────────────────────────────
export async function rememberLaylaBubble(bubble, btn) {
  var txt = (bubble && (bubble.innerText || bubble.textContent) || '').trim();
  if (!txt) {
    showToast('Nothing to remember');
    return;
  }
  if (txt.length > 12000) {
    showToast('Message too long; copy a shorter excerpt');
    return;
  }
  if (btn) btn.disabled = true;
  try {
    var res = await fetch('/learn/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: txt, type: 'fact', tags: 'ui:remember' }),
    });
    var d = await res.json();
    if (d.ok) {
      showToast('Saved to learnings');
      if (btn) {
        btn.textContent = 'saved';
        setTimeout(function () { btn.textContent = 'remember'; btn.disabled = false; }, 2000);
      }
    } else {
      showToast(d.error || 'Save failed');
      if (btn) btn.disabled = false;
    }
  } catch (e) {
    showToast('Error: ' + (e && e.message || e));
    if (btn) btn.disabled = false;
  }
}

// ── Edit an earlier message (ChatGPT-style): swap the bubble for an inline editor; on save,
//    truncate the conversation from this message onward server-side, drop the downstream transcript,
//    and resend the edited text through the normal send() pipeline so a fresh reply regenerates. ──
function beginEditUserMessage(msgDiv, bubble, editBtn) {
  if (!msgDiv || msgDiv.querySelector('.msg-edit-box')) return;   // already editing
  if (window._laylaSendBusy) { try { showToast('Wait for the current reply to finish.'); } catch (_e) {} return; }
  var original = (bubble.innerText || bubble.textContent || '').trim();
  bubble.style.display = 'none';
  if (editBtn) editBtn.style.display = 'none';

  var box = document.createElement('div');
  box.className = 'msg-edit-box';
  var ta = document.createElement('textarea');
  ta.className = 'msg-edit-textarea';
  ta.value = original;
  ta.rows = Math.min(12, Math.max(2, original.split('\n').length));
  box.appendChild(ta);

  var row = document.createElement('div');
  row.className = 'msg-edit-actions';
  var saveBtn = document.createElement('button');
  saveBtn.type = 'button';
  saveBtn.className = 'msg-edit-save';
  saveBtn.textContent = 'Save & regenerate';
  var cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'msg-edit-cancel';
  cancelBtn.textContent = 'Cancel';
  row.appendChild(saveBtn);
  row.appendChild(cancelBtn);
  box.appendChild(row);
  msgDiv.appendChild(box);
  ta.focus();
  try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch (_e) {}

  function restore() {
    try { box.remove(); } catch (_e) {}
    bubble.style.display = '';
    if (editBtn) editBtn.style.display = '';
  }
  cancelBtn.onclick = function (e) { e.stopPropagation(); restore(); };
  ta.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { e.preventDefault(); restore(); }
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); saveBtn.click(); }
  });
  saveBtn.onclick = function (e) {
    e.stopPropagation();
    var edited = (ta.value || '').trim();
    if (!edited) { try { showToast('Message cannot be empty.'); } catch (_x) {} return; }
    if (window._laylaSendBusy) { try { showToast('Wait for the current reply to finish.'); } catch (_x) {} return; }
    saveBtn.disabled = true; cancelBtn.disabled = true; saveBtn.textContent = 'Regenerating…';
    resendEditedUserMessage(msgDiv, edited).catch(function (err) {
      console.debug('edit resend failed', err);
      try { showToast('Could not edit the message.'); } catch (_x) {}
      saveBtn.disabled = false; cancelBtn.disabled = false; saveBtn.textContent = 'Save & regenerate';
      restore();
    });
  };
}

async function resendEditedUserMessage(msgDiv, editedText) {
  var chat = document.getElementById('chat');
  if (!chat) return;
  var cid = window.currentConversationId || '';

  // Which user message is this (0-based among rendered user bubbles)? The DOM order matches the DB
  // insertion order, so the same index selects the right persisted row to truncate from.
  var userMsgs = Array.prototype.slice.call(chat.querySelectorAll('.msg-you'));
  var idx = userMsgs.indexOf(msgDiv);

  if (cid && idx >= 0) {
    try {
      var res = await fetch('/conversations/' + encodeURIComponent(cid) + '/messages?limit=2000');
      var data = await res.json();
      if (data && data.ok && Array.isArray(data.messages)) {
        var dbUser = data.messages.filter(function (m) { return m.role === 'user'; });
        var target = dbUser[idx];
        if (target && target.id) {
          await fetch('/conversations/' + encodeURIComponent(cid) + '/truncate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ from_message_id: target.id }),
          });
        }
      }
    } catch (_e) { console.debug('edit truncate skipped', _e); }
  }

  // Drop this message node and the entire transcript after it (old reply + any later turns).
  var node = msgDiv;
  while (node) { var next = node.nextSibling; try { chat.removeChild(node); } catch (_e) {} node = next; }

  // Resend through the normal pipeline so the edited turn re-appends + a fresh reply streams.
  var input = document.getElementById('msg-input');
  if (input) {
    input.value = editedText;
    try { if (typeof window.toggleSendButton === 'function') window.toggleSendButton(); } catch (_e) {}
  }
  if (typeof window.send === 'function') {
    await window.send();
  } else if (input) {
    try { showToast('Edited — press Send to regenerate.'); } catch (_e) {}
  }
}

// ── Main chat message renderer ────────────────────────────────────────────────
export function addMsg(role, text, aspectName, deliberated, steps, uxStates, memoryInfluenced, reasoningTreeSummary, answerQuality) {
  hideEmpty();
  var chat = document.getElementById('chat');
  if (!chat) return;
  var div = document.createElement('div');
  div.className = 'msg msg-' + (role === 'you' ? 'you' : 'layla');

  // ── Label row ──
  var label = document.createElement('div');
  label.className = 'msg-label' + (role === 'layla' ? ' msg-label-layla' : '');
  if (role === 'you') {
    var nameSpan = document.createElement('span');
    nameSpan.textContent = 'You';
    label.appendChild(nameSpan);
  } else {
    var brand = document.createElement('span');
    brand.className = 'msg-brand';
    brand.textContent = 'Layla';
    label.appendChild(brand);
    var facet = facetMetaFromNameOrId(aspectName || window.currentAspect);
    if (facet) {
      var chip = document.createElement('span');
      chip.className = 'msg-facet-chip';
      // Wrap the sigil in its own node so the canonical .aspect-sigil rule normalizes it
      // (node-based, no innerHTML — keeps the existing zero-injection surface).
      var _sig = document.createElement('span');
      _sig.className = 'aspect-sigil';
      _sig.textContent = facet.sym;
      chip.appendChild(_sig);
      chip.appendChild(document.createTextNode(' ' + facet.name));
      chip.title = 'Facet (voice)';
      label.appendChild(chip);
    } else if (aspectName) {
      var chip2 = document.createElement('span');
      chip2.className = 'msg-facet-chip msg-facet-unknown';
      chip2.textContent = String(aspectName);
      label.appendChild(chip2);
    } else {
      var chip3 = document.createElement('span');
      chip3.className = 'msg-facet-chip msg-facet-unknown';
      chip3.textContent = '◇ facet';
      chip3.title = 'Session aspect: ' + (window.currentAspect || 'morrigan');
      label.appendChild(chip3);
    }
  }

  // ── Timestamp ──
  var ts = document.createElement('span');
  ts.className = 'msg-ts';
  var now = new Date();
  ts.textContent = now.getHours().toString().padStart(2, '0') + ':' + now.getMinutes().toString().padStart(2, '0');
  label.appendChild(ts);

  // ── Bubble ──
  var bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  bubble.title = 'Click to copy';
  if (role === 'layla') {
    text = cleanLaylaText(text || '', facet && facet.id);   // gate on THIS message's aspect, not the session's
    if (typeof marked !== 'undefined') {
      var md = document.createElement('div');
      md.className = 'md-content';
      var parsed = '';
      try { parsed = marked.parse(text || ''); } catch (_) { parsed = (text || '').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
      md.innerHTML = sanitizeHtml(parsed);
      enhanceCodeBlocks(md);   // syntax highlight + copy + apply-to-file buttons
      bubble.appendChild(md);
    } else {
      bubble.textContent = text;
    }
  } else {
    bubble.textContent = text;
  }

  // ── Copy & remember buttons (Layla messages) ──
  if (role === 'layla') {
    var copyBtn = document.createElement('button');
    copyBtn.className = 'msg-copy-btn';
    copyBtn.textContent = 'copy';
    copyBtn.title = 'Copy response';
    copyBtn.setAttribute('aria-label', 'Copy response');
    copyBtn.onclick = function (ev) {
      ev.stopPropagation();
      var txt = (bubble.innerText || bubble.textContent || '').trim();
      if (txt && navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(function () {
          copyBtn.textContent = 'copied';
          copyBtn.classList.add('copied');
          setTimeout(function () { copyBtn.textContent = 'copy'; copyBtn.classList.remove('copied'); }, 1500);
        }).catch(function () {});
      }
    };
    label.appendChild(copyBtn);

    var rememberBtn = document.createElement('button');
    rememberBtn.className = 'msg-remember-btn';
    rememberBtn.type = 'button';
    rememberBtn.textContent = 'remember';
    rememberBtn.title = 'Save this reply as a learning';
    rememberBtn.setAttribute('aria-label', 'Remember this message');
    rememberBtn.onclick = function (ev) {
      ev.stopPropagation();
      rememberLaylaBubble(bubble, rememberBtn);
    };
    label.appendChild(rememberBtn);

    var correctBtn = document.createElement('button');
    correctBtn.className = 'msg-correct-btn';
    correctBtn.type = 'button';
    correctBtn.textContent = 'correct';
    correctBtn.title = 'Correct a fact in this message';
    correctBtn.setAttribute('aria-label', 'Correct a fact');
    correctBtn.onclick = function (ev) {
      ev.stopPropagation();
      openFactCorrectionForm(bubble, correctBtn);
    };
    label.appendChild(correctBtn);
  }

  // ── Edit button (user messages): ChatGPT-style edit + regenerate-from-here ──
  if (role === 'you') {
    var editBtn = document.createElement('button');
    editBtn.className = 'msg-edit-btn';
    editBtn.type = 'button';
    editBtn.textContent = 'edit';
    editBtn.title = 'Edit this message and regenerate the reply from here';
    editBtn.setAttribute('aria-label', 'Edit this message');
    editBtn.onclick = function (ev) {
      ev.stopPropagation();
      beginEditUserMessage(div, bubble, editBtn);
    };
    label.appendChild(editBtn);
  }

  div.appendChild(label);
  div.appendChild(bubble);

  // ── UX state badges ──
  if (Array.isArray(uxStates) && uxStates.length > 0) {
    var badges = document.createElement('div');
    badges.className = 'ux-state-badges';
    uxStates.forEach(function (s) {
      var b = document.createElement('span');
      b.className = 'ux-state-badge';
      b.textContent = UX_STATE_LABELS[s] || s;
      badges.appendChild(b);
    });
    div.appendChild(badges);
  }

  // ── Memory attribution ──
  if (Array.isArray(memoryInfluenced) && memoryInfluenced.length > 0) {
    var mem = document.createElement('div');
    mem.className = 'memory-attribution';
    mem.textContent = 'Used memory: ' + (memoryInfluenced.includes('learnings') && memoryInfluenced.includes('semantic_recall') ? 'learnings & recall' : memoryInfluenced.includes('learnings') ? 'learnings' : 'recall');
    div.appendChild(mem);
  }

  // ── Tool trace (steps) ──
  if (steps && steps.length > 0) {
    var trace = document.createElement('details');
    trace.className = 'tool-trace';
    trace.innerHTML = '<summary>What she did (' + steps.length + ')</summary>';
    var pre = document.createElement('div');
    pre.className = 'tool-trace-content';
    pre.textContent = steps.map(function (s) {
      var act = (s && (s.action || s.tool)) ? String(s.action || s.tool) : '?';
      var r = (s && s.result != null) ? s.result : null;
      try {
        if (r && typeof r === 'object' && !Array.isArray(r)) {
          var ok = (typeof r.ok === 'boolean') ? (r.ok ? 'ok' : 'fail') : '';
          var msg = (r.message || r.error || r.reason || r.status || '');
          var m = (typeof msg === 'string') ? msg : String(msg || '');
          var tail = m ? (' — ' + m.replace(/\s+/g, ' ').trim().slice(0, 180)) : '';
          return act + (ok ? (' [' + ok + ']') : '') + tail;
        }
        var txt = (typeof r === 'string') ? r : JSON.stringify(r);
        return act + ': ' + String(txt || '').slice(0, 200);
      } catch (_) {
        return act + ': [unserializable]';
      }
    }).join('\n');
    trace.appendChild(pre);
    div.appendChild(trace);
  }

  // ── Deliberation indicator / transcript ──
  if (deliberated) {
    var d = document.createElement('details');
    d.className = 'tool-trace';
    d.style.borderLeft = '2px solid var(--violet,#8844cc)';
    d.innerHTML = '<summary style="color:var(--violet,#8844cc);font-size:0.68rem">✦ She deliberated</summary><div class="think-bubble">She weighed this with her inner voices before answering.</div>';
    div.appendChild(d);
  }
  // Attach full deliberation metadata if present (stored by SSE handler)
  if (div._deliberationMeta) {
    _renderDeliberationTranscript(div, div._deliberationMeta);
  }

  // ── Reasoning tree summary ──
  _renderReasoningTreeSummary(div, reasoningTreeSummary);

  // ── Honesty / confidence indicator (only when she's uncertain) ──
  _renderAnswerQuality(div, answerQuality);

  chat.appendChild(div);
  chat.scrollTop = chat.scrollHeight;
  return div;
}

// Feedback door: a 👍/👎 bar posting to /feedback (the record_feedback write path, which had no UI
// producer — so the feedback_hint_for_prompt read path was structurally empty). Attached to a
// finalized assistant answer (not error bubbles). One vote per message; the chosen button lights up.
export function attachFeedbackBar(container, answerText, goalText) {
  if (!container || container.querySelector('.msg-feedback')) return;
  var bar = document.createElement('div');
  bar.className = 'msg-feedback';
  var mk = function (rating, glyph, title) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'msg-fb-btn';
    b.title = title;
    b.textContent = glyph;
    b.setAttribute('aria-label', title);
    b.onclick = function (ev) {
      ev.stopPropagation();
      fetch('/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          rating: rating,
          goal: goalText || '',
          answer: (answerText || '').slice(0, 8000),
          conversation_id: (window.currentConversationId || ''),
        }),
      }).then(function () {
        bar.querySelectorAll('.msg-fb-btn').forEach(function (x) { x.disabled = true; });
        b.classList.add('chosen');
        showToast(rating === 'up' ? 'Thanks — glad it helped' : 'Thanks — noted for next time');
      }).catch(function () { showToast('Could not send feedback'); });
    };
    return b;
  };
  bar.appendChild(mk('up', '👍', 'Good answer'));
  bar.appendChild(mk('down', '👎', 'Needs work'));
  container.appendChild(bar);
}

// ── Deliberation transcript renderer ──────────────────────────────────────────
var ASPECT_SYMBOLS = {
  morrigan: '⚔', nyx: '✦', echo: '◎', eris: '⚡', cassandra: '⌖', lilith: '⊛'
};
var MODE_LABELS = {
  debate: '⚔ Debate (2 aspects)',
  council: '⊛ Council (3 aspects)',
  tribunal: '✦ Tribunal (all aspects)',
};

export function _renderDeliberationTranscript(msgDiv, meta) {
  if (!meta || !meta.mode || meta.mode === 'solo') return;
  var container = document.createElement('details');
  container.className = 'deliberation';
  container.open = false;

  var aspects = meta.participating_aspects || [];
  var labelDelib = MODE_LABELS[meta.mode] || ('✦ ' + meta.mode);
  var summaryEl = document.createElement('summary');
  summaryEl.className = 'deliberation-label';
  summaryEl.innerHTML = labelDelib + ' — <span style="opacity:0.7">' + aspects.length + ' voices</span>';
  container.appendChild(summaryEl);

  // Aspect responses
  var responses = meta.aspect_responses || {};
  var critiques = meta.critiques || {};
  var hasResponses = Object.keys(responses).length > 0;
  var hasCritiques = Object.keys(critiques).length > 0;

  if (hasResponses) {
    var respSection = document.createElement('div');
    respSection.style.cssText = 'margin-top:6px;display:flex;flex-direction:column;gap:6px';
    aspects.forEach(function (asp) {
      if (!responses[asp]) return;
      var card = document.createElement('div');
      card.style.cssText = 'padding:6px 8px;border-left:2px solid var(--asp-' + asp + ', var(--violet));background:rgba(0,0,0,0.2);border-radius:2px';
      var header = document.createElement('div');
      header.style.cssText = 'font-size:0.66rem;font-weight:600;color:var(--asp-' + asp + ', var(--text));margin-bottom:3px;text-transform:uppercase;letter-spacing:0.08em';
      header.textContent = (ASPECT_SYMBOLS[asp] || ((facetMetaFromNameOrId(asp) || {}).sym) || '◇') + ' ' + asp;
      card.appendChild(header);
      var body = document.createElement('div');
      body.style.cssText = 'font-size:0.72rem;color:var(--text);line-height:1.4;white-space:pre-wrap';
      // Clean each per-voice card (reasoning traces / control markers / leading labels leaked into
      // the raw aspect POV text otherwise render verbatim in the transcript sub-cards).
      body.textContent = cleanLaylaText(String(responses[asp] || ''), asp).trim().slice(0, 800);   // gate on the card's OWN aspect
      card.appendChild(body);

      // Show critique for this aspect if available
      if (hasCritiques && critiques[asp]) {
        var crit = document.createElement('div');
        crit.style.cssText = 'margin-top:4px;padding:4px 6px;font-size:0.66rem;color:var(--text-dim);border-top:1px solid rgba(255,255,255,0.06);font-style:italic';
        crit.textContent = '↳ Critique: ' + cleanLaylaText(String(critiques[asp] || ''), asp).trim().slice(0, 400);
        card.appendChild(crit);
      }
      respSection.appendChild(card);
    });
    container.appendChild(respSection);
  }

  // Synthesis notes
  if (meta.synthesis_notes) {
    var synth = document.createElement('div');
    synth.style.cssText = 'margin-top:6px;padding:6px 8px;background:rgba(61,0,80,0.2);border:1px solid var(--border);border-radius:3px;font-size:0.68rem;color:var(--text-dim)';
    synth.innerHTML = '<strong style="color:var(--asp);font-size:0.62rem;letter-spacing:0.1em;text-transform:uppercase">Synthesis</strong>';
    var synthBody = document.createElement('div');
    synthBody.style.cssText = 'margin-top:3px;white-space:pre-wrap';
    // Clean synthesis_notes like the sibling per-voice cards (L687/L694) — it's raw synthesis-model
    // prose, so a leaked label / <think> trace / [EARNED_TITLE:…] marker would otherwise render verbatim.
    synthBody.textContent = cleanLaylaText(String(meta.synthesis_notes || '')).trim().slice(0, 600);
    synth.appendChild(synthBody);
    container.appendChild(synth);
  }

  msgDiv.appendChild(container);
}

// ── Separator ─────────────────────────────────────────────────────────────────
export function addSeparator() {
  var chat = document.getElementById('chat');
  if (!chat) return;
  var sep = document.createElement('div');
  sep.className = 'separator';
  sep.textContent = '✦';
  chat.appendChild(sep);
}

// ── Typing indicator system ───────────────────────────────────────────────────
var _laylaTypingMetaTimer = null;
var _laylaTypingStartedAt = 0;
var _laylaTypingPhaseTimers = [];

export function laylaClearTypingPhases() {
  _laylaTypingPhaseTimers.forEach(function (tid) { try { clearTimeout(tid); } catch (_) {} });
  _laylaTypingPhaseTimers = [];
}

export function laylaStartNonStreamTypingPhases() {
  laylaClearTypingPhases();
  var phases = [
    { delay: 1200, key: 'thinking' },
    { delay: 8000, key: 'still_working' },
    { delay: 25000, key: 'preparing_reply' },
  ];
  phases.forEach(function (ph) {
    _laylaTypingPhaseTimers.push(setTimeout(function () {
      if (document.getElementById('typing-wrap')) laylaUpdateTypingUx(ph.key);
    }, ph.delay));
  });
}

export function laylaUpdateTypingUx(uxKey) {
  var wrap = document.getElementById('typing-wrap');
  if (!wrap) return;
  var labelText = UX_STATE_LABELS[uxKey] || uxKey;
  var statusEl = wrap.querySelector('.tool-status-label');
  if (!statusEl) {
    statusEl = document.createElement('div');
    statusEl.className = 'tool-status-label';
    var bub = wrap.querySelector('.msg-bubble');
    if (bub) bub.appendChild(statusEl);
  }
  statusEl.textContent = labelText;
  var metaEl = wrap.querySelector('.memory-attribution');
  if (!metaEl) {
    metaEl = document.createElement('div');
    metaEl.className = 'memory-attribution';
    var bub2 = wrap.querySelector('.msg-bubble');
    if (bub2) bub2.appendChild(metaEl);
  }
  if (!_laylaTypingStartedAt) _laylaTypingStartedAt = Date.now();
  var secs = Math.max(0, Math.floor((Date.now() - _laylaTypingStartedAt) / 1000));
  metaEl.textContent = 'Status: ' + labelText + ' | elapsed: ' + secs + 's';
  try {
    if (window.LaylaUI && typeof window.LaylaUI.applyToTypingWrap === 'function')
      window.LaylaUI.applyToTypingWrap(wrap, uxKey);
  } catch (_) {}
}

export function laylaRemoveTypingIndicator() {
  var w = document.getElementById('typing-wrap');
  if (w) w.remove();
  if (_laylaTypingMetaTimer) {
    clearInterval(_laylaTypingMetaTimer);
    _laylaTypingMetaTimer = null;
  }
  laylaClearTypingPhases();
  _laylaTypingStartedAt = 0;
  try {
    if (window.LaylaUI && typeof window.LaylaUI.clearBodyPhase === 'function') window.LaylaUI.clearBodyPhase();
  } catch (_) {}
}

export function laylaShowTypingIndicator(aspectId, initialUxKey) {
  hideEmpty();
  var chatEl = document.getElementById('chat');
  if (!chatEl) return;
  var key = initialUxKey || 'connecting';
  var existing = document.getElementById('typing-wrap');
  if (existing) {
    laylaUpdateTypingUx(key);
    return;
  }
  var w = document.createElement('div');
  w.className = 'msg msg-layla';
  w.id = 'typing-wrap';
  _laylaTypingStartedAt = Date.now();
  var labelText = UX_STATE_LABELS[key] || key;
  w.innerHTML = '<div class="msg-label msg-label-layla">' + formatLaylaLabelHtml(aspectId) + '</div><div class="msg-bubble typing-indicator"><div class="typing-dots"><span></span><span></span><span></span></div><div class="tool-status-label">' + labelText + '</div><div class="memory-attribution">Status: ' + labelText + ' | elapsed: 0s</div></div>';
  chatEl.appendChild(w);
  if (_laylaTypingMetaTimer) clearInterval(_laylaTypingMetaTimer);
  _laylaTypingMetaTimer = setInterval(function () {
    var active = document.getElementById('typing-wrap');
    if (!active) return;
    var metaEl = active.querySelector('.memory-attribution');
    var statusLabelEl = active.querySelector('.tool-status-label');
    var status = (statusLabelEl && statusLabelEl.textContent) || 'Thinking';
    if (metaEl) {
      var secs = Math.max(0, Math.floor((Date.now() - _laylaTypingStartedAt) / 1000));
      metaEl.textContent = 'Status: ' + status + ' | elapsed: ' + secs + 's';
    }
  }, 500);
  try {
    if (window.LaylaUI && typeof window.LaylaUI.applyToTypingWrap === 'function')
      window.LaylaUI.applyToTypingWrap(w, key);
  } catch (_) {}
  chatEl.scrollTop = chatEl.scrollHeight;
}

// ── Reasoning chain helpers ───────────────────────────────────────────────────
export function laylaEnsureReasoningChain(msgLaylaDiv) {
  var msgBub = msgLaylaDiv.querySelector('.msg-bubble');
  if (!msgBub) return null;
  var chain = msgBub.querySelector('.layla-reasoning-chain');
  if (!chain) {
    chain = document.createElement('details');
    chain.className = 'layla-reasoning-chain tool-trace';
    chain.open = true;
    chain.innerHTML = '<summary class="layla-reasoning-summary">Reasoning</summary><div class="layla-reasoning-steps"></div>';
    var md = msgBub.querySelector('.md-content');
    if (md) msgBub.insertBefore(chain, md);
    else msgBub.insertBefore(chain, msgBub.firstChild);
  }
  return chain;
}

export function laylaAppendReasoningStep(msgLaylaDiv, text, stepNum) {
  var chain = laylaEnsureReasoningChain(msgLaylaDiv);
  if (!chain) return;
  var steps = chain.querySelector('.layla-reasoning-steps');
  if (!steps) return;
  var n = stepNum && Number(stepNum) > 0 ? Number(stepNum) : (steps.children.length + 1);
  var row = document.createElement('div');
  row.className = 'layla-reasoning-step';
  row.innerHTML = '<span class="layla-reasoning-step-n">' + n + '.</span><div class="layla-reasoning-step-body"></div>';
  row.querySelector('.layla-reasoning-step-body').textContent = String(text || '');
  steps.appendChild(row);
  var sum = chain.querySelector('.layla-reasoning-summary');
  if (sum) sum.textContent = 'Reasoning · ' + steps.children.length + ' steps';
}

// ── Retry last message ────────────────────────────────────────────────────────
export function retryLastMessage() {
  if (!window._lastDisplayMsg) return;
  if (window.laylaChatFSM && !window.laylaChatFSM.canSend()) return;
  var chat = document.getElementById('chat');
  var input = document.getElementById('msg-input');
  if (!chat || !input) return;
  var nodes = Array.prototype.slice.call(chat.children);
  var toRemove = [];
  var foundLayla = false, foundSep = false, foundYou = false;
  for (var i = nodes.length - 1; i >= 0; i--) {
    var n = nodes[i];
    if (n.id === 'typing-wrap') { toRemove.push(n); continue; }
    if (!foundLayla && n.classList.contains('msg-layla')) { foundLayla = true; toRemove.push(n); continue; }
    if (foundLayla && !foundSep && n.classList.contains('separator')) { foundSep = true; toRemove.push(n); continue; }
    if (foundSep && !foundYou && n.classList.contains('msg-you')) { foundYou = true; toRemove.push(n); break; }
  }
  toRemove.forEach(function (el) { el.remove(); });
  input.value = window._lastDisplayMsg;
  toggleSendButton();
  if (typeof window.send === 'function') window.send();
}

// ── FSM chat chrome sync ──────────────────────────────────────────────────────
export function laylaSyncChatChromeFromFSM(state) {
  try {
    var st = String(state || (window.laylaChatFSM && window.laylaChatFSM.getState && window.laylaChatFSM.getState()) || '');
    var canSend = !(window.laylaChatFSM && window.laylaChatFSM.canSend) ? true : !!window.laylaChatFSM.canSend();
    var inFlight = st === 'sending' || st === 'streaming';
    // setCancelSendVisible is in the core (layla-app.js)
    try {
      var cancelBtn = document.getElementById('cancel-send-btn');
      if (cancelBtn) cancelBtn.style.display = inFlight ? 'inline-block' : 'none';
      // Show the composer "Regenerate" button once idle with a prior turn to redo
      // (it was display:none and nothing ever un-hid it — retryLastMessage works).
      var retryBtn = document.getElementById('retry-btn');
      if (retryBtn) retryBtn.style.display = (!inFlight && !!window._lastDisplayMsg) ? 'inline-block' : 'none';
    } catch (_) {}
    toggleSendButton();
    if (!canSend && st !== 'sending' && st !== 'streaming') {
      window._laylaSendBusy = false;
    }
  } catch (_) {}
}

// laylaOnChatState callback — installed via initChatRender
export function laylaOnChatState(st) {
  laylaSyncChatChromeFromFSM(st);
  try {
    if (typeof localStorage !== 'undefined' && localStorage.getItem('layla_debug_fsm') === '1') {
      try { sessionStorage.setItem('layla_chat_fsm_state', String(st || '')); } catch (_) {}
    }
  } catch (_) {}
}

// ── Send button toggle ────────────────────────────────────────────────────────
export function toggleSendButton() {
  var input = document.getElementById('msg-input');
  var btn = document.getElementById('send-btn');
  if (input && btn) {
    // Always leave button clickable so Send works even if input listener misses; send() no-ops when empty
    btn.disabled = false;
    btn.classList.toggle('send-empty', !(input.value && input.value.trim()));
  }
}

// ── Fact correction UI (Gap 6) ────────────────────────────────────────────────

export function openFactCorrectionForm(bubble, btn) {
  // Check if form already exists
  var existing = bubble.parentElement.querySelector('.fact-correction-form');
  if (existing) { existing.remove(); return; }

  var form = document.createElement('div');
  form.className = 'fact-correction-form';
  form.style.cssText = 'margin-top:8px;padding:10px;background:var(--code-bg);border:1px solid var(--border);border-radius:8px;font-size:0.72rem;';
  form.innerHTML =
    '<div style="color:var(--asp);margin-bottom:6px;font-weight:600">Correct a fact</div>' +
    '<label style="display:block;margin-bottom:4px;color:var(--text-dim)">What\'s wrong (select text above or type):</label>' +
    '<textarea class="fc-query" rows="2" style="width:100%;box-sizing:border-box;padding:6px;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:4px;font-family:inherit;font-size:0.72rem;resize:vertical" data-i18n-placeholder="pui.verify_incorrect" placeholder="The incorrect statement…"></textarea>' +
    '<label style="display:block;margin:6px 0 4px;color:var(--text-dim)">Correct version:</label>' +
    '<textarea class="fc-correction" rows="2" style="width:100%;box-sizing:border-box;padding:6px;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:4px;font-family:inherit;font-size:0.72rem;resize:vertical" data-i18n-placeholder="pui.verify_correct" placeholder="The correct information…"></textarea>' +
    '<div style="display:flex;gap:6px;margin-top:8px">' +
      '<button type="button" class="fc-submit" style="padding:5px 14px;background:var(--asp-mid);border:1px solid var(--asp);color:var(--text);border-radius:6px;cursor:pointer;font-family:inherit;font-size:0.68rem">Submit correction</button>' +
      '<button type="button" class="fc-cancel" style="padding:5px 14px;background:transparent;border:1px solid var(--border);color:var(--text-dim);border-radius:6px;cursor:pointer;font-family:inherit;font-size:0.68rem">Cancel</button>' +
    '</div>' +
    '<div class="fc-status" style="margin-top:6px;font-size:0.65rem;color:var(--text-dim)"></div>';

  // Pre-fill with selected text if any
  var sel = window.getSelection();
  if (sel && sel.toString().trim() && bubble.contains(sel.anchorNode)) {
    form.querySelector('.fc-query').value = sel.toString().trim();
  }

  form.querySelector('.fc-cancel').onclick = function () { form.remove(); };
  form.querySelector('.fc-submit').onclick = function () {
    submitFactCorrection(form);
  };

  bubble.parentElement.appendChild(form);
}

export function submitFactCorrection(form) {
  var query = (form.querySelector('.fc-query').value || '').trim();
  var correction = (form.querySelector('.fc-correction').value || '').trim();
  var status = form.querySelector('.fc-status');
  if (!query || !correction) {
    if (status) status.textContent = 'Both fields are required.';
    return;
  }
  if (status) { status.textContent = 'Submitting…'; status.style.color = 'var(--asp)'; }
  var aspect = (typeof window.currentAspect !== 'undefined') ? window.currentAspect : '';
  fetch('/learn/correct', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: query, correction: correction, aspect_id: aspect })
  })
  .then(function (r) { return r.json(); })
  .then(function (d) {
    if (d.ok) {
      if (status) { status.textContent = 'Corrected! Old → new fact updated.'; status.style.color = '#6dffb3'; }
      setTimeout(function () { form.remove(); }, 2000);
      showToast('Fact corrected');
    } else {
      if (status) { status.textContent = 'Error: ' + (d.error || 'unknown'); status.style.color = '#dd6666'; }
    }
  })
  .catch(function (e) {
    if (status) { status.textContent = 'Network error: ' + e.message; status.style.color = '#dd6666'; }
  });
}

// ── Init (installs callback bridge) ───────────────────────────────────────────
export function initChatRender() {
  // Install the FSM callback on window so compat.js bridge picks it up
  window.laylaOnChatState = laylaOnChatState;
}
