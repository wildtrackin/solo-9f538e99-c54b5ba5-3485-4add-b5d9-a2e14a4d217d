'use strict';
/* DMX512 联调台前端：编辑场景 -> 调用后端运行真实 Verilator RTL 仿真 ->
 * 渲染每槽解码、输出更新拍、诊断分类、Canvas 波形与锁存检查结论。 */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const PHASE_LABELS = ['起始位', 'D0', 'D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7', '停止1', '停止2'];
const FRAME_LENGTHS = [5, 8, 16, 32, 64, 128, 256, 513];

const STATE = {
  meta: null,
  scn: null,
  resp: null,
  slotFilter: 'key',
  slotPage: 0,
  pageSize: 50,
  waveFrame: 0,
  running: false,
  presetName: null,
};

/* ------------------------------ utils ------------------------------ */
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function hex2(n) { return '0x' + Number(n).toString(16).padStart(2, '0').toUpperCase(); }
function clampInt(v, lo, hi, dflt) {
  const n = Number(v);
  if (!Number.isFinite(n)) return dflt;
  return Math.max(lo, Math.min(hi, Math.round(n)));
}
let toastTimer = null;
function toast(msg, isErr = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast show' + (isErr ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = 'toast'; }, 3600);
}
async function api(path, opts) {
  const res = await fetch(path, opts);
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = (data && data.error) ? data.error : `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}
function setRunStatus(msg, kind) {
  const el = $('#runStatus');
  el.textContent = msg || '';
  el.className = 'run-status' + (kind ? ' ' + kind : '');
}

/* ------------------------------ init ------------------------------ */
document.addEventListener('DOMContentLoaded', init);

async function init() {
  bindStaticControls();
  try {
    STATE.meta = await api('/api/meta');
    renderPresetButtons();
    renderLatch(STATE.meta.lint);
    renderSelfcheckBadge(STATE.meta.selfcheck);
  } catch (e) {
    toast('加载元信息失败：' + e.message, true);
  }
  try {
    const health = await api('/api/health');
    const b = $('#engineBadge');
    b.textContent = 'RTL 引擎：' + (health.verilator || 'Verilator');
    b.className = 'badge ' + (health.sim_exists ? 'badge-ok' : 'badge-err');
    b.title = health.sim_bin;
  } catch (_) { /* badge stays */ }

  STATE.scn = STATE.meta && STATE.meta.default_scenario ? JSON.parse(JSON.stringify(STATE.meta.default_scenario)) : fallbackScenario();
  renderEditor();
  renderAddrChanges();
  updateAddrHint();
  runSimulation(true);
  loadReportPreview();
}

function fallbackScenario() {
  const slots = [0, 11, 22, 33, 42];
  return {
    schema: 'dmx-bench/v1', title: '默认场景', addr_initial: 1,
    reset_cycles: 6, idle_cycles: 24,
    frames: [{ slots, pre_break_bits: 24, mab_bits: 2, bad_stop: null, early_break: null }],
    addr_changes: [],
  };
}

/* ------------------------------ presets ------------------------------ */
function renderPresetButtons() {
  const row = $('#presetRow');
  row.innerHTML = '';
  (STATE.meta.presets || []).forEach(p => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'preset-btn';
    b.dataset.preset = p.name;
    b.textContent = p.title.length > 22 ? p.title.slice(0, 21) + '…' : p.title;
    b.title = p.title;
    b.addEventListener('click', () => loadPreset(p.name));
    row.appendChild(b);
  });
}

async function loadPreset(name) {
  try {
    const doc = await api('/api/preset/' + encodeURIComponent(name));
    STATE.scn = JSON.parse(JSON.stringify(doc.scenario));
    STATE.presetName = name;
    $$('.preset-btn').forEach(b => b.classList.toggle('active', b.dataset.preset === name));
    renderEditor();
    renderAddrChanges();
    updateAddrHint();
    await runSimulation(true);
    toast('已载入预设：' + (STATE.scn.title || name));
  } catch (e) {
    toast('载入预设失败：' + e.message, true);
  }
}

/* ------------------------------ editor ------------------------------ */
function updateAddrHint() {
  const a = clampInt(STATE.scn.addr_initial, 1, 509, 1);
  $('#addrInitialInput').value = a;
  $('#addrHint').textContent = `四路 = 槽 ${a}、${a + 1}、${a + 2}、${a + 3}`;
}

function slotCellClass(f, s) {
  const scn = STATE.scn;
  const a = clampInt(scn.addr_initial, 1, 509, 1);
  const fr = scn.frames[f];
  const cls = [];
  if (s === 0) cls.push('slot0');
  if (s >= a && s <= a + 3) cls.push('target');
  if (fr && fr.bad_stop && fr.bad_stop.slot === s) cls.push('fault-slot');
  if (fr && fr.early_break && fr.early_break.slot === s) cls.push('fault-slot');
  return cls.join(' ');
}

function optionsHtml(list, selected) {
  return list.map(o => {
    const v = typeof o === 'object' ? o.v : o;
    const t = typeof o === 'object' ? o.t : o;
    return `<option value="${esc(v)}"${String(v) === String(selected) ? ' selected' : ''}>${esc(t)}</option>`;
  }).join('');
}

function renderEditor() {
  const root = $('#editor');
  root.innerHTML = STATE.scn.frames.map((fr, f) => {
    const n = fr.slots.length;
    const lenOpts = FRAME_LENGTHS.includes(n) ? FRAME_LENGTHS : FRAME_LENGTHS.concat([n]).sort((a, b) => a - b);
    const bs = fr.bad_stop;
    const eb = fr.early_break;
    const slotOpts = Array.from({ length: n }, (_, s) => ({ v: s, t: '槽 ' + s }));
    const cellOpts = PHASE_LABELS.map((t, c) => ({ v: c, t: `${c} · ${t}` }));
    return `
    <div class="frame-card${(bs || eb) ? ' fault-active' : ''}" data-f="${f}">
      <div class="frame-head">
        <div class="frame-title">
          <span class="frame-index">帧 ${f + 1}</span>
          <select data-action="frame-length" data-f="${f}" title="槽数（含槽0起始码）">
            ${optionsHtml(lenOpts, n)}
          </select>
          <span class="muted">${n} 槽</span>
        </div>
        <button type="button" class="btn btn-small btn-danger-ghost" data-action="remove-frame" data-f="${f}" ${STATE.scn.frames.length <= 1 ? 'disabled' : ''}>删除帧</button>
      </div>
      <div class="frame-meta">
        <label class="field">帧前 Break（位）
          <input type="number" min="0" max="512" data-f="${f}" data-key="pre_break_bits" value="${fr.pre_break_bits}">
        </label>
        <label class="field">MAB 高电平（位）
          <input type="number" min="0" max="64" data-f="${f}" data-key="mab_bits" value="${fr.mab_bits}">
        </label>
        <span class="muted">默认 break 24 位（≥22 合格）、MAB 2 位（要求≥1）</span>
      </div>
      <div class="slot-grid-wrap">
        <div class="slot-grid">
          ${fr.slots.map((v, s) => `
            <div class="slot-cell ${slotCellClass(f, s)}" data-f="${f}" data-s="${s}">
              <label title="槽 ${s}${s === 0 ? '（起始码）' : ''}">${s}</label>
              <input type="number" min="0" max="255" step="1" value="${v}" data-slot-input data-f="${f}" data-s="${s}" inputmode="numeric" aria-label="帧${f + 1}槽${s}数值">
            </div>`).join('')}
        </div>
      </div>
      <div class="slot-grid-legend">
        <span><i class="dot dot-purple"></i>槽 0 起始码</span>
        <span><i class="dot dot-blue"></i>A～A+3 目标通道（按上方 A）</span>
        <span><i class="dot dot-red"></i>故障槽</span>
        <span>输入 0～255（十进制），LSB 先发</span>
      </div>

      <div class="fault-block">
        <div class="fault-row">
          <label class="fault-title"><input type="checkbox" data-fault="bad_stop" data-f="${f}" data-key="enabled" ${bs ? 'checked' : ''}>坏停止位</label>
          <label class="field">槽 <select data-fault="bad_stop" data-f="${f}" data-key="slot">${optionsHtml(slotOpts, bs ? bs.slot : Math.min(4, n - 1))}</select></label>
          <label class="field">位置
            <select data-fault="bad_stop" data-f="${f}" data-key="which">
              <option value="first"${bs && bs.which === 'first' ? ' selected' : ''}>停止位1 为低</option>
              <option value="second"${bs && bs.which === 'second' ? ' selected' : ''}>停止位2 为低</option>
              <option value="both"${!bs || bs.which === 'both' ? ' selected' : ''}>两个停止位都低</option>
            </select>
          </label>
          <label class="field">坏后粘低 <input type="number" min="0" max="512" data-fault="bad_stop" data-f="${f}" data-key="stick_bits" value="${bs ? bs.stick_bits : 24}"> 位</label>
          <span class="muted">粘低≥22 位即演变为 break；填 0 表示线路随后恢复</span>
        </div>
        <div class="fault-row early">
          <label class="fault-title"><input type="checkbox" data-fault="early_break" data-f="${f}" data-key="enabled" ${eb ? 'checked' : ''}>提前 Break</label>
          <label class="field">槽 <select data-fault="early_break" data-f="${f}" data-key="slot">${optionsHtml(slotOpts, eb ? eb.slot : Math.min(2, n - 1))}</select></label>
          <label class="field">时刻(cell) <select data-fault="early_break" data-f="${f}" data-key="cell">${optionsHtml(cellOpts, eb ? eb.cell : 5)}</select></label>
          <label class="field">Break <input type="number" min="1" max="512" data-fault="early_break" data-f="${f}" data-key="break_bits" value="${eb ? eb.break_bits : 24}"> 位</label>
          <label class="field">MAB <input type="number" min="0" max="64" data-fault="early_break" data-f="${f}" data-key="mab_bits" value="${eb ? eb.mab_bits : 2}"> 位</label>
        </div>
      </div>
    </div>`;
  }).join('');
}

function renderAddrChanges() {
  const root = $('#addrChanges');
  const frames = STATE.scn.frames;
  root.innerHTML = STATE.scn.addr_changes.map((ch, i) => {
    const slotOpts = Array.from({ length: frames[ch.frame] ? frames[ch.frame].slots.length : 1 },
      (_, s) => ({ v: s, t: '槽 ' + s }));
    return `
    <div class="addr-change-row" data-i="${i}" data-mode="${ch.mode}">
      <span class="frame-index">时刻 ${i + 1}</span>
      <div class="ac-fields">
        <select data-ac="${i}" data-key="mode" title="时刻类型">
          <option value="in_frame"${ch.mode === 'in_frame' ? ' selected' : ''}>帧内（指定槽/cell）</option>
          <option value="after_frame"${ch.mode === 'after_frame' ? ' selected' : ''}>帧间（该帧结束后的 break）</option>
        </select>
        <label class="field">帧 <select data-ac="${i}" data-key="frame">${optionsHtml(frames.map((_, f) => ({ v: f, t: '帧 ' + (f + 1) })), ch.frame)}</select></label>
        <label class="field ac-inframe">槽 <select data-ac="${i}" data-key="slot">${optionsHtml(slotOpts, ch.slot ?? 0)}</select></label>
        <label class="field ac-inframe">cell <select data-ac="${i}" data-key="cell">${optionsHtml(PHASE_LABELS.map((t, c) => ({ v: c, t: c + '·' + t })), ch.cell ?? 0)}</select></label>
        <label class="field">新 A <input type="number" min="1" max="509" data-ac="${i}" data-key="addr" value="${ch.addr}"></label>
      </div>
      <button type="button" class="btn btn-small btn-danger-ghost" data-action="remove-addr-change" data-i="${i}">删除</button>
    </div>`;
  }).join('') || '<p class="muted">暂无地址变更：A 始终使用上方起始地址。可添加“帧内改地址”时刻验证下一帧生效。</p>';
}

function refreshSlotHighlights() {
  const a = clampInt(STATE.scn.addr_initial, 1, 509, 1);
  $$('.slot-cell').forEach(cell => {
    const f = Number(cell.dataset.f), s = Number(cell.dataset.s);
    cell.classList.toggle('target', s >= a && s <= a + 3);
    const fr = STATE.scn.frames[f];
    const fault = (fr.bad_stop && fr.bad_stop.slot === s) || (fr.early_break && fr.early_break.slot === s);
    cell.classList.toggle('fault-slot', !!fault);
  });
}

/* ------------------------------ editor events ------------------------------ */
function bindStaticControls() {
  $('#runBtn').addEventListener('click', () => runSimulation(false));
  $('#lintRunBtn').addEventListener('click', runLintCheck);
  $('#exportBtn').addEventListener('click', exportScenario);
  $('#importBtn').addEventListener('click', () => $('#importFile').click());
  $('#importFile').addEventListener('change', importScenario);
  $('#addFrameBtn').addEventListener('click', addFrame);
  $('#slotPrev').addEventListener('click', () => { STATE.slotPage = Math.max(0, STATE.slotPage - 1); renderSlotTable(); });
  $('#slotNext').addEventListener('click', () => { STATE.slotPage += 1; renderSlotTable(); });
  $$('#slotFilter .filter-btn').forEach(b => b.addEventListener('click', () => {
    STATE.slotFilter = b.dataset.filter;
    STATE.slotPage = 0;
    $$('#slotFilter .filter-btn').forEach(x => x.classList.toggle('active', x === b));
    renderSlotTable();
  }));
  $('#addrInitialInput').addEventListener('input', e => {
    STATE.scn.addr_initial = clampInt(e.target.value, 1, 509, 1);
    updateAddrHint();
    refreshSlotHighlights();
  });
  $('#addrChanges').addEventListener('click', onAddrClick);
  $('#addrChanges').addEventListener('change', onAddrChange);
  $('#addrChanges').addEventListener('input', onAddrInput);
  $('#editor').addEventListener('click', onEditorClick);
  $('#editor').addEventListener('change', onEditorChange);
  $('#editor').addEventListener('input', onEditorInput);
}

function onEditorClick(e) {
  const btn = e.target.closest('button[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;
  const f = Number(btn.dataset.f);
  if (action === 'remove-frame') {
    if (STATE.scn.frames.length <= 1) return;
    STATE.scn.frames.splice(f, 1);
    STATE.scn.addr_changes = STATE.scn.addr_changes.filter(ch => ch.frame < STATE.scn.frames.length);
    renderEditor(); renderAddrChanges();
  }
}

function onEditorChange(e) {
  const t = e.target;
  // 故障使能复选框
  if (t.matches('input[data-fault][data-key="enabled"]')) {
    const f = Number(t.dataset.f), kind = t.dataset.fault;
    if (t.checked) {
      const n = STATE.scn.frames[f].slots.length;
      STATE.scn.frames[f][kind] = kind === 'bad_stop'
        ? { slot: Math.min(4, n - 1), which: 'both', stick_bits: 24, mab_bits: 2 }
        : { slot: Math.min(2, n - 1), cell: 5, break_bits: 24, mab_bits: 2 };
    } else {
      STATE.scn.frames[f][kind] = null;
    }
    renderEditor();
    return;
  }
  // 故障参数
  if (t.dataset.fault) {
    const f = Number(t.dataset.f), kind = t.dataset.fault, key = t.dataset.key;
    const obj = STATE.scn.frames[f][kind];
    if (!obj) return;
    obj[key] = ['slot', 'cell', 'stick_bits', 'break_bits', 'mab_bits'].includes(key)
      ? clampInt(t.value, key === 'cell' ? 0 : 0, key === 'cell' ? 10 : 512, obj[key])
      : t.value;
    if (key === 'slot') refreshSlotHighlights();
    return;
  }
  // 帧槽数
  if (t.matches('select[data-action="frame-length"]')) {
    const f = Number(t.dataset.f);
    const n = clampInt(t.value, 1, 513, 8);
    const old = STATE.scn.frames[f].slots;
    const next = old.slice(0, n);
    while (next.length < n) next.push(0);
    STATE.scn.frames[f].slots = next;
    const bs = STATE.scn.frames[f].bad_stop, eb = STATE.scn.frames[f].early_break;
    if (bs && bs.slot >= n) bs.slot = n - 1;
    if (eb && eb.slot >= n) eb.slot = n - 1;
    renderEditor(); renderAddrChanges();
    return;
  }
  // 帧级时序参数（select 没有，这里兜底）
  if (t.dataset.key && t.closest('.frame-meta')) {
    const f = Number(t.dataset.f);
    STATE.scn.frames[f][t.dataset.key] = clampInt(t.value, 0, 512, STATE.scn.frames[f][t.dataset.key]);
  }
}

function onEditorInput(e) {
  const t = e.target;
  if (t.matches('input[data-slot-input]')) {
    const f = Number(t.dataset.f), s = Number(t.dataset.s);
    STATE.scn.frames[f].slots[s] = clampInt(t.value, 0, 255, 0);
    return;
  }
  if (t.dataset.fault) {
    const f = Number(t.dataset.f), kind = t.dataset.fault, key = t.dataset.key;
    const obj = STATE.scn.frames[f][kind];
    if (obj && ['stick_bits', 'break_bits', 'mab_bits'].includes(key)) {
      obj[key] = clampInt(t.value, 0, 512, obj[key]);
    }
    return;
  }
  if (t.dataset.key && t.closest('.frame-meta')) {
    const f = Number(t.dataset.f);
    const max = t.dataset.key === 'mab_bits' ? 64 : 512;
    STATE.scn.frames[f][t.dataset.key] = clampInt(t.value, 0, max, STATE.scn.frames[f][t.dataset.key]);
  }
}

function onAddrClick(e) {
  const btn = e.target.closest('button[data-action="remove-addr-change"]');
  if (!btn) return;
  const i = Number(btn.dataset.i);
  STATE.scn.addr_changes.splice(i, 1);
  renderAddrChanges();
}
function onAddrChange(e) {
  const t = e.target;
  if (!t.dataset.ac) return;
  const i = Number(t.dataset.ac), key = t.dataset.key;
  const ch = STATE.scn.addr_changes[i];
  if (!ch) return;
  if (key === 'mode') {
    ch.mode = t.value;
    const row = $(`.addr-change-row[data-i="${i}"]`);
    if (row) row.dataset.mode = t.value;
  } else if (key === 'frame') {
    ch.frame = clampInt(t.value, 0, STATE.scn.frames.length - 1, 0);
    if (ch.mode === 'in_frame') { ch.slot = 0; ch.cell = 0; }
    renderAddrChanges();
  } else if (key === 'slot' || key === 'cell' || key === 'addr') {
    ch[key] = clampInt(t.value, key === 'addr' ? 1 : 0, key === 'addr' ? 509 : (key === 'cell' ? 10 : 512), ch[key]);
  }
}
function onAddrInput(e) {
  const t = e.target;
  if (!t.dataset.ac || t.dataset.key !== 'addr') return;
  const i = Number(t.dataset.ac);
  STATE.scn.addr_changes[i].addr = clampInt(t.value, 1, 509, 1);
}

function addFrame() {
  STATE.scn.frames.push({
    slots: [0, 0, 0, 0, 0, 0, 0, 0],
    pre_break_bits: 24, mab_bits: 2, bad_stop: null, early_break: null,
  });
  renderEditor(); renderAddrChanges();
  $('#editorCol').scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
  toast('已添加一帧');
}

function exportScenario() {
  const blob = new Blob([JSON.stringify(STATE.scn, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'dmx-scenario.json';
  a.click();
  URL.revokeObjectURL(a.href);
}
function importScenario(e) {
  const file = e.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const doc = JSON.parse(reader.result);
      const scn = doc.scenario && !doc.frames ? doc.scenario : (doc.frames ? doc : doc.scenario);
      if (!scn || !Array.isArray(scn.frames)) throw new Error('缺少 frames');
      STATE.scn = scn;
      STATE.presetName = null;
      $$('.preset-btn').forEach(b => b.classList.remove('active'));
      renderEditor(); renderAddrChanges(); updateAddrHint();
      runSimulation(true);
      toast('已导入场景：' + (scn.title || file.name));
    } catch (err) {
      toast('导入失败：' + err.message, true);
    }
  };
  reader.readAsText(file);
  e.target.value = '';
}

/* ------------------------------ simulation ------------------------------ */
async function runSimulation(silent) {
  if (STATE.running) return;
  STATE.running = true;
  const btn = $('#runBtn');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> RTL 仿真运行中…';
  setRunStatus('正在编译/播放周期激励并运行 Verilator 仿真（场景越大周期越多，通常 < 1s）…', '');
  try {
    const resp = await api('/api/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(STATE.scn),
    });
    STATE.resp = resp;
    STATE.waveFrame = 0;
    STATE.slotPage = 0;
    renderResults(resp);
    setRunStatus(`完成：${resp.result.cycles.toLocaleString()} 个时钟周期，仿真耗时 ${resp.elapsed_s}s。${resp.sim_stdout}`, 'ok');
    if (!silent) toast('RTL 仿真完成，结果已刷新');
  } catch (e) {
    setRunStatus('仿真失败：' + e.message, 'err');
    toast('仿真失败：' + e.message, true);
  } finally {
    STATE.running = false;
    btn.disabled = false;
    btn.textContent = '▶ 运行 RTL 仿真';
  }
}

/* ------------------------------ results ------------------------------ */
function renderResults(resp) {
  const r = resp.result, ann = r.annotated, tl = resp.timeline;
  $('#simMeta').textContent = `${r.tool} · ${r.cycles.toLocaleString()} 拍 · ${resp.elapsed_s}s`;

  setStat('statCycles', r.cycles.toLocaleString(), '');
  setStat('statBreaks', r.rtl_break_count, r.rtl_break_count > 0 ? 'warn' : 'bad');
  setStat('statSlots', r.rtl_slot_count, '');
  setStat('statUpdates', ann.updates.length, ann.updates.length > 0 ? 'good' : 'bad');
  const matchEl = $('#statMatch');
  if (ann.all_slots_match) {
    matchEl.textContent = `${ann.slot_rows ?? ann.slots_table.length}/${ann.slots_table.length} 槽全部一致 ✓`;
    matchEl.className = 'stat-value good';
  } else {
    matchEl.textContent = `${ann.decode_mismatches} 处不一致 ✗`;
    matchEl.className = 'stat-value bad';
  }

  const fo = r.final_outputs;
  for (let i = 1; i <= 4; i++) {
    const v = fo['ch' + i];
    const el = $('#outCh' + i), hx = $('#outHex' + i);
    el.textContent = v;
    hx.textContent = hex2(v);
    const card = el.closest('.out-ch');
    card.classList.remove('flash');
    void card.offsetWidth;
    card.classList.add('flash');
  }

  renderUpdateTable(ann.updates);
  renderDiagTable(ann);
  renderSlotTable();
  renderFrameTabs(tl);
  drawWaveform(STATE.waveFrame);
}

function setStat(id, text, cls) {
  const el = $('#' + id);
  el.textContent = text;
  el.className = 'stat-value' + (cls ? ' ' + cls : '');
}

function renderUpdateTable(updates) {
  const tb = $('#updateTable tbody');
  if (!updates.length) {
    tb.innerHTML = `<tr><td colspan="9" class="muted" style="text-align:center;padding:18px">
      本场景没有任何一帧满足“起始码 0 且 A～A+3 四槽收齐”，4 路输出保持原值。</td></tr>`;
    return;
  }
  tb.innerHTML = updates.map((u, i) => `
    <tr>
      <td class="num">${i + 1}</td>
      <td class="num"><b>${u.cycle}</b></td>
      <td>${u.frame == null ? '—' : '帧 ' + (u.frame + 1)}</td>
      <td class="num">A=${u.addr_lat}</td>
      ${u.ch.map(v => `<td class="num">${v} <span class="muted">${hex2(v)}</span></td>`).join('')}
      <td><span class="tag tag-ok">同拍更新</span></td>
    </tr>`).join('');
}

function renderDiagTable(ann) {
  const rows = [];
  ann.breaks.forEach(b => rows.push({
    cycle: b.cycle, cls: 'tag-warn', type: 'Break 合格',
    detail: `连续低电平达到 22 位阈值，RTL 进入 break 流程（当前状态 ${b.state}）`,
  }));
  ann.mabs.forEach(m => rows.push({
    cycle: m.cycle, cls: 'tag-info', type: 'MAB 满足',
    detail: `break 后高电平保持 ≥1 位，帧武装并锁存地址 A=${m.addr_lat}`,
  }));
  const classMap = {
    bad_stop: ['tag-bad', '坏停止位', e => `第 ${e.idx} 槽停止位采样为低 → 本帧作废，输出保持，等待下一 break`],
    early_break: ['tag-warn', '提前 Break', e => `第 ${e.slot ?? e.idx} 槽附近提前出现长低电平，槽解码中止并由 break 检测器接管`],
    break_sync: ['tag-purple', 'Break 再同步', e => `帧间长低电平被位解码器先判为停止位异常（槽号 ${e.idx}），随后 22 位 break 合格并重新同步——协议内正常现象`],
    other: ['tag-bad', '帧错误', e => `帧错误事件（槽号 ${e.idx}，状态 ${e.state}）`],
  };
  ann.framing_errors.forEach(e => {
    const [cls, type, fn] = classMap[e.error_class] || classMap.other;
    rows.push({ cycle: e.cycle, cls, type, detail: fn(e) });
  });
  rows.sort((a, b) => a.cycle - b.cycle);
  const tb = $('#diagTable tbody');
  tb.innerHTML = rows.length ? rows.map(r => `
    <tr class="${r.type.includes('再同步') ? 'row-sync' : ''}">
      <td class="num">${r.cycle}</td>
      <td><span class="tag ${r.cls}">${r.type}</span></td>
      <td>${r.frame == null ? '—' : '帧 ' + (r.frame + 1)}</td>
      <td>${esc(r.detail)}</td>
    </tr>`).join('')
    : `<tr><td colspan="4" class="muted" style="text-align:center;padding:16px">无诊断事件</td></tr>`;
}

/* ------------------------------ slot table ------------------------------ */
function filteredSlotRows() {
  const rows = STATE.resp.result.annotated.slots_table;
  if (STATE.slotFilter === 'all') return rows;
  if (STATE.slotFilter === 'mismatch') return rows.filter(r => r.match === false);
  return rows.filter(r => r.idx === 0 ||
    (Number.isInteger(r.addr_lat) && r.addr_lat >= 1 && r.idx >= r.addr_lat && r.idx <= r.addr_lat + 3));
}

function renderSlotTable() {
  if (!STATE.resp) return;
  const rows = filteredSlotRows();
  const pages = Math.max(1, Math.ceil(rows.length / STATE.pageSize));
  STATE.slotPage = Math.min(STATE.slotPage, pages - 1);
  const slice = rows.slice(STATE.slotPage * STATE.pageSize, (STATE.slotPage + 1) * STATE.pageSize);
  const tb = $('#slotTable tbody');
  tb.innerHTML = slice.map(r => `
    <tr class="${r.match === false ? 'row-fault' : ''}">
      <td class="num">${r.cycle}</td>
      <td>${r.frame == null ? '—' : (r.frame + 1)}</td>
      <td class="num"><b>${r.idx}</b></td>
      <td>${r.start_ok ? '<span class="match-ok">低✓</span>' : '<span class="match-bad">高✗</span>'}</td>
      <td class="num">${r.data}</td>
      <td class="num">${hex2(r.data)}</td>
      <td>${r.stop_ok ? '<span class="match-ok">高✓</span>' : '<span class="match-bad">低✗</span>'}</td>
      <td class="num">${r.expected == null ? '—' : r.expected}</td>
      <td>${r.match === true ? '<span class="match-ok">一致 ✓</span>' : r.match === false ? '<span class="match-bad">不一致 ✗</span>' : '—'}</td>
    </tr>`).join('');
  $('#slotCountLabel').textContent = `共 ${rows.length} 行（RTL 总解码 ${STATE.resp.result.rtl_slot_count} 槽）`;
  $('#slotPageLabel').textContent = `第 ${STATE.slotPage + 1}/${pages} 页`;
  $('#slotPrev').disabled = STATE.slotPage === 0;
  $('#slotNext').disabled = STATE.slotPage >= pages - 1;
}

/* ------------------------------ waveform ------------------------------ */
function renderFrameTabs(tl) {
  const tabs = $('#frameTabs');
  tabs.innerHTML = '';
  tl.frame_ranges.forEach((fr, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'frame-tab' + (i === STATE.waveFrame ? ' active' : '');
    b.textContent = `帧 ${fr.frame + 1}${fr.truncated ? '（截断）' : ''} · ${fr.slot_count}槽`;
    b.addEventListener('click', () => {
      STATE.waveFrame = i;
      $$('.frame-tab', tabs).forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      drawWaveform(i);
    });
    tabs.appendChild(b);
  });
}

function niceStep(range, targetTicks) {
  const raw = Math.max(1, range / targetTicks);
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / pow;
  const m = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return m * pow;
}

function drawWaveform(fi) {
  const canvas = $('#waveCanvas');
  const wrap = $('#waveScroll');
  if (!STATE.resp) return;
  const tl = STATE.resp.timeline;
  const fr = tl.frame_ranges[fi];
  if (!fr) return;
  const start = fr.start, end = Math.max(fr.end, start + 8);
  const span = end - start;

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const cellEquiv = span / 8;
  let cw = Math.max(2, Math.min(12, Math.floor(9000 / Math.max(1, cellEquiv))));
  let ppc = cw / 8;
  let W = Math.round(span * ppc);
  if (W > 16000) { W = 16000; ppc = W / span; cw = ppc * 8; }
  const H = 286;
  canvas.style.width = W + 'px';
  canvas.style.height = H + 'px';
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return; // 无 2D 上下文（如极简环境）时静默跳过波形绘制
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.font = '10px ui-monospace, Menlo, Consolas, monospace';

  const x = c => (c - start) * ppc;
  const yHigh = 46, yLow = 84, laneTop = 30, laneH = 60;

  // 背景
  ctx.fillStyle = '#fcfdff';
  ctx.fillRect(0, 0, W, H);

  // 段底色
  tl.segments.forEach(s => {
    if (s.end <= start || s.start >= end) return;
    const x0 = x(Math.max(s.start, start)), x1 = x(Math.min(s.end, end));
    if (s.kind === 'break') { ctx.fillStyle = 'rgba(217,119,6,0.16)'; ctx.fillRect(x0, laneTop, Math.max(1, x1 - x0), laneH); }
    else if (s.kind === 'mab') { ctx.fillStyle = 'rgba(5,150,105,0.12)'; ctx.fillRect(x0, laneTop, Math.max(1, x1 - x0), laneH); }
  });

  // 低电平 run 底色 + 波形阶梯
  const runs = [];
  tl.segments.forEach(s => {
    if (s.kind === 'break' && s.end > start && s.start < end)
      runs.push({ s: Math.max(s.start, start), e: Math.min(s.end, end), level: 0 });
    if (s.kind === 'mab' && s.end > start && s.start < end)
      runs.push({ s: Math.max(s.start, start), e: Math.min(s.end, end), level: 1 });
  });
  tl.cells.forEach(c => {
    if (c.end > start && c.start < end)
      runs.push({ s: Math.max(c.start, start), e: Math.min(c.end, end), level: c.level, fault: c.fault });
  });
  runs.sort((a, b) => a.s - b.s);

  runs.forEach(r => {
    if (r.level === 0) {
      ctx.fillStyle = 'rgba(30,41,59,0.10)';
      ctx.fillRect(x(r.s), laneTop, Math.max(1, x(r.e) - x(r.s)), laneH);
    }
    if (r.fault) {
      ctx.fillStyle = 'rgba(220,38,38,0.28)';
      ctx.fillRect(x(r.s), laneTop, Math.max(2, x(r.e) - x(r.s)), laneH);
      ctx.strokeStyle = 'rgba(220,38,38,0.9)';
      ctx.lineWidth = 1;
      ctx.strokeRect(x(r.s) + .5, laneTop + .5, Math.max(1, x(r.e) - x(r.s)) - 1, laneH - 1);
    }
  });

  // 波形线
  ctx.strokeStyle = '#0f172a';
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  let curY = yHigh;
  runs.forEach((r, i) => {
    const y = r.level === 1 ? yHigh : yLow;
    const x0 = x(r.s), x1 = x(r.e);
    if (i === 0) ctx.moveTo(x0, y);
    else { ctx.lineTo(x0, curY); ctx.lineTo(x0, y); }
    ctx.lineTo(x1, y);
    curY = y;
  });
  ctx.stroke();

  // 顶部周期轴
  const step = niceStep(span, Math.max(4, Math.floor(W / 90)));
  ctx.fillStyle = '#64748b';
  ctx.strokeStyle = '#e2e8f0';
  ctx.lineWidth = 1;
  for (let c = Math.ceil(start / step) * step; c < end; c += step) {
    const xx = x(c);
    ctx.beginPath(); ctx.moveTo(xx, 20); ctx.lineTo(xx, 26); ctx.stroke();
    ctx.fillText(String(c), xx + 2, 14);
  }

  // 槽号刻度
  const slotWidth = 88 * ppc;
  const stride = Math.max(1, Math.ceil(26 / Math.max(1, slotWidth)));
  ctx.textAlign = 'left';
  tl.cells.forEach(c => {
    if (c.cell !== 0 || c.start < start || c.start >= end) return;
    if (c.slot % stride !== 0 && c.slot !== 0) return;
    const xx = x(c.start);
    ctx.strokeStyle = 'rgba(37,99,235,0.35)';
    ctx.beginPath(); ctx.moveTo(xx, 92); ctx.lineTo(xx, 98); ctx.stroke();
    ctx.fillStyle = c.slot === 0 ? '#7c3aed' : '#41506b';
    ctx.font = '9.5px ui-monospace, Menlo, monospace';
    ctx.fillText('S' + c.slot, xx + 1, 110);
    ctx.font = '10px ui-monospace, Menlo, Consolas, monospace';
  });

  // 事件车道
  const evs = STATE.resp.result.events.filter(e => e.cycle >= start && e.cycle <= end + 8);
  evs.forEach(e => {
    const xx = x(e.cycle);
    if (e.kind === 'slot') {
      ctx.strokeStyle = 'rgba(37,99,235,0.55)';
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(xx, 120); ctx.lineTo(xx, 128); ctx.stroke();
    } else if (e.kind === 'break') {
      ctx.fillStyle = '#d97706';
      ctx.beginPath(); ctx.moveTo(xx, 118); ctx.lineTo(xx - 4, 128); ctx.lineTo(xx + 4, 128); ctx.closePath(); ctx.fill();
    } else if (e.kind === 'mab') {
      ctx.fillStyle = '#059669';
      ctx.beginPath(); ctx.arc(xx, 124, 3.2, 0, Math.PI * 2); ctx.fill();
    } else if (e.kind === 'framing') {
      ctx.strokeStyle = '#dc2626'; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(xx - 4, 120); ctx.lineTo(xx + 4, 128);
      ctx.moveTo(xx + 4, 120); ctx.lineTo(xx - 4, 128); ctx.stroke();
    } else if (e.kind === 'update') {
      ctx.strokeStyle = '#ca8a04'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(xx, 28); ctx.lineTo(xx, H - 26); ctx.stroke();
    }
  });
  tl.addr_events.forEach(a => {
    if (a.cycle < start || a.cycle > end) return;
    const xx = x(a.cycle);
    ctx.strokeStyle = 'rgba(124,58,237,0.8)'; ctx.lineWidth = 1.4; ctx.setLineDash([5, 4]);
    ctx.beginPath(); ctx.moveTo(xx, 28); ctx.lineTo(xx, H - 26); ctx.stroke();
    ctx.setLineDash([]);
  });

  // 底部标注（更新 / 地址），简单错行
  ctx.font = '10px ui-monospace, Menlo, monospace';
  let labelRow = 0, lastX = -1e9;
  const putLabel = (cycle, text, color) => {
    const xx = x(cycle);
    if (xx - lastX < 150) labelRow = (labelRow + 1) % 3; else labelRow = 0;
    lastX = xx;
    const yy = H - 12 - labelRow * 13;
    const w = ctx.measureText(text).width + 10;
    ctx.fillStyle = color;
    ctx.fillRect(xx + 3, yy - 11, w, 15);
    ctx.fillStyle = '#fff';
    ctx.fillText(text, xx + 8, yy);
  };
  ann_updates_in_frame(fi).forEach(u => putLabel(u.cycle, `更新@${u.cycle} A=${u.addr_lat} ${u.ch.join('/')}`, '#ca8a04'));
  tl.addr_events.filter(a => a.cycle >= start && a.cycle <= end)
    .forEach(a => putLabel(a.cycle, `A→${a.addr}@${a.cycle}`, '#7c3aed'));

  // 鼠标读值
  canvas.onmousemove = ev => {
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const c = Math.round(start + mx / ppc);
    let near = '';
    const cell = tl.cells.find(c2 => c >= c2.start && c < c2.end);
    if (cell) near = ` · 槽 ${cell.slot} ${cell.label || cell.phase}${cell.fault ? ' [故障]' : ''}`;
    $('#waveReadout').textContent = `周期 ${c}（帧内 +${c - start}）${near}`;
  };
  canvas.onmouseleave = () => { $('#waveReadout').textContent = '移动鼠标查看周期'; };
  wrap.scrollLeft = 0;
}

function ann_updates_in_frame(fi) {
  if (!STATE.resp) return [];
  const fr = STATE.resp.timeline.frame_ranges[fi];
  return STATE.resp.result.annotated.updates.filter(u => u.frame === fi && u.cycle >= fr.start && u.cycle <= fr.end + 8);
}

/* ------------------------------ latch / report ------------------------------ */
function renderTopBadges() { /* 占位（init 中分别设置） */ }

function renderSelfcheckBadge(sc) {
  const b = $('#selfcheckBadge');
  if (!sc) { b.textContent = '自测：未运行'; b.className = 'badge badge-muted'; return; }
  const ok = sc.failed === 0;
  b.textContent = `自测 ${sc.passed}/${sc.total} 通过`;
  b.className = 'badge ' + (ok ? 'badge-ok' : 'badge-err');
}

function renderLatch(lint) {
  const body = $('#latchBody');
  const logPre = $('#lintLog');
  const badge = $('#lintBadge');
  if (!lint || !lint.conclusion) {
    body.innerHTML = '<p class="muted">暂无检查结果，点击“重新运行 Verilator 检查”。</p>';
    return;
  }
  const c = lint.conclusion, st = lint.structural || {}, vl = lint.verilator || {};
  body.innerHTML = `
    <div class="latch-verdict ${c.ok ? 'pass' : 'review'}">
      <div class="latch-icon">${c.ok ? '✓' : '!'}</div>
      <div class="latch-text">
        <strong>锁存器检查结论：${c.level}${c.latch_inferred ? '（发现 LATCH）' : '（未推断锁存器）'}</strong>
        <p>${esc(c.text)}</p>
        <div class="latch-meta">
          <span class="tag ${c.lint_clean ? 'tag-ok' : 'tag-bad'}">Verilator --Wall 退出码 ${vl.returncode ?? '—'} · 告警 ${vl.warning_count ?? 0}</span>
          <span class="tag ${st.combinational_always_blocks === 0 ? 'tag-ok' : 'tag-bad'}">组合 always 块 ${st.combinational_always_blocks ?? '—'}</span>
          <span class="tag ${st.synchronous_reset_present ? 'tag-ok' : 'tag-bad'}">单时钟同步复位 ${st.synchronous_reset_present ? '有' : '无'}</span>
          <span class="tag tag-info">时序块 ${st.posedge_clk_blocks ?? '—'} 个均为 posedge clk</span>
        </div>
      </div>
    </div>`;
  logPre.textContent = (vl.log && vl.log.trim()) ? vl.log : 'Verilator --lint-only --Wall 无任何输出（零告警、无 LATCH）。';
  badge.textContent = '锁存检查：' + (c.ok ? 'PASS ✓' : '需复核');
  badge.className = 'badge badge-link ' + (c.ok ? 'badge-ok' : 'badge-warn');
}

async function runLintCheck() {
  const btn = $('#lintRunBtn');
  btn.disabled = true;
  btn.textContent = '检查中…';
  try {
    const lint = await api('/api/lint', { method: 'POST' });
    renderLatch(lint);
    toast('锁存器检查完成：' + lint.conclusion.level);
  } catch (e) {
    toast('lint 运行失败：' + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = '重新运行 Verilator 检查';
  }
}

async function loadReportPreview() {
  try {
    const txt = await api('/api/report');
    $('#reportPreview').textContent = typeof txt === 'string' ? txt : JSON.stringify(txt, null, 2);
  } catch (_) {
    $('#reportPreview').textContent = '（尚未生成 selfcheck-report.md；运行 scripts/selfcheck.py 或在 Docker 构建时自动生成）';
  }
}
