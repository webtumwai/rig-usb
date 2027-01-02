'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

let state = null, fsList = { items: [], active: null }, currentTab = 'overview';

// เปิดผ่านเครื่องแม่ (/rig/<id>/) → ROOT = หน้าเครื่องแม่ · ทุกคำขอเป็น path สัมพัทธ์ เครื่องแม่ส่ง /api/ ต่อไปเครื่องลูกให้
const RIG_VIEW = location.pathname.match(/^(.*\/)rig\/([0-9a-f]+)\//);
const ROOT = RIG_VIEW ? RIG_VIEW[1] : location.pathname.replace(/[^/]*$/, '');
async function api(path, body, retried) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Hive': '1' }, body: JSON.stringify(body) };
  const r = await fetch(path.replace(/^\//, ''), opt);
  const j = await r.json().catch(() => ({}));
  if (j.farm_auth && !retried) {  // เครื่องแม่ยังไม่รู้รหัสของเครื่องลูกนี้ → ถามครั้งเดียวแล้วจำไว้
    const pw = prompt(`${j.error}
(รหัสผ่านเว็บที่ตั้งไว้ใน dashboard.conf ของเครื่อง ${j.rig})`);
    if (pw) {
      const s = await fetch(ROOT + 'api/farm/secret', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Hive': '1' },
        body: JSON.stringify({ id: j.farm_auth, password: pw }) }).then(x => x.json()).catch(() => ({}));
      if (s.ok) return api(path, body, true);
      toast(s.error || 'จำรหัสไม่สำเร็จ', true);
    }
  }
  if (!r.ok || j.ok === false) throw new Error(j.error || r.statusText);
  return j;
}
function toast(msg, err) {
  const d = document.createElement('div'); d.textContent = msg; if (err) d.className = 'err';
  $('#toast').appendChild(d); setTimeout(() => d.remove(), err ? 7000 : 3500);
}
function fmtHash(h) {
  h = +h || 0; const u = ['H/s','kH/s','MH/s','GH/s','TH/s']; let i = 0;
  while (h >= 1000 && i < u.length - 1) { h /= 1000; i++; }
  return `${h.toFixed(h >= 100 ? 1 : 2)} ${u[i]}`;
}
function fmtDur(s) {
  s = Math.max(0, Math.floor(s || 0)); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}
const n0 = v => v == null ? '—' : Math.round(v);
const tclass = t => t == null ? '' : t >= 80 ? 't-hot' : t >= 70 ? 't-warm' : 't-ok';

// ---------- tabs ----------
$('#tabs').addEventListener('click', e => {
  const b = e.target.closest('button[data-tab]'); if (!b) return;
  currentTab = b.dataset.tab;
  $$('#tabs button').forEach(x => x.classList.toggle('active', x === b));
  $$('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + currentTab));
  if (currentTab === 'overview') loadFarmLayouts();
  if (currentTab === 'coins') loadCoins();
  if (currentTab === 'fs') loadFs();
  if (currentTab === 'wallets') loadWallets();
  if (['oc', 'wd', 'settings'].includes(currentTab)) loadConfig();
  if (currentTab === 'log') loadLog();
  if (currentTab === 'farm') loadFarm();
});

// ---------- miner control ----------
$$('[data-act]').forEach(b => b.addEventListener('click', async () => {
  const act = b.dataset.act;
  if (act === 'stop' && !confirm('หยุดขุด?')) return;
  b.disabled = true;
  try { await api('/api/miner/' + act, {}); toast({start:'เริ่มขุดแล้ว',stop:'หยุดขุดแล้ว',restart:'รีสตาร์ทแล้ว'}[act]); }
  catch (e) { toast(e.message, true); }
  b.disabled = false; refresh();
}));

// ---------- หน้าที่ของการ์ด (ขุด / AI / แบ่งเวลา) ----------
document.addEventListener('change', async e => {
  const sel = e.target.closest('select.role'); if (!sel) return;
  sel.disabled = true;
  try {
    await api('/api/gpu/role', { bus: sel.dataset.bus, role: sel.value });
    toast({ mine: '⛏️ การ์ดนี้ขุดตลอด (Create-ai จะไม่ใช้)', ai: '🤖 การ์ดนี้ไว้รัน AI อย่างเดียว', auto: '🔁 แบ่งเวลา: ขุดตอน AI ว่าง หยุดให้เองเมื่อ AI ทำงาน' }[sel.value]);
  } catch (err) { toast(err.message, true); }
  sel.disabled = false; sel.blur(); refresh();
});

// ---------- overview ----------
function render() {
  const s = state; if (!s) return;
  const win = (s.rig.platform || 'windows') === 'windows';
  if (!document.body.classList.contains('plat-' + (s.rig.platform || 'windows'))) {
    document.body.classList.add('plat-' + (s.rig.platform || 'windows'));
    $('#platLabel').textContent = win ? 'Windows' : s.rig.platform === 'usb' ? 'USB · Linux' : 'Linux';
    if (!win) document.querySelector('#fsForm [name=exe_path]')?.setAttribute('placeholder', '/opt/rig/miners/lolMiner/lolMiner');
  }
  const ips = (s.rig.ips || []).map(ip => `${ip}:${location.port || 80}`);
  $('#rigName').textContent = s.rig.worker;
  $('#rigIds').textContent = [s.rig.farm_id && `Farm ${s.rig.farm_id}`, s.rig.rig_id && `Rig ${s.rig.rig_id}`, s.rig.hostname !== s.rig.worker && s.rig.hostname, !win && !RIG_VIEW && ips.length && `เปิดจากเครื่องอื่น: ${ips.join(', ')}`, s.rig.oc_ready ? 'OC พร้อม' : 'OC ไม่พร้อม'].filter(Boolean).join(' · ');
  const on = s.miner.running;
  const waiting = !on && s.miner.wanted && s.miner.role_stopped;  // พักขุดเพราะ AI ใช้การ์ด
  const badge = $('#minerBadge');
  badge.textContent = on ? (s.miner.gpu_ids ? `กำลังขุด (${s.miner.gpu_ids.length} ใบ)` : 'กำลังขุด') : waiting ? 'พักขุด · AI ใช้การ์ด' : 'หยุด';
  badge.className = 'badge ' + (on ? 'on' : waiting ? 'wait' : 'off');
  document.title = on ? `${fmtHash(s.stats.total)} · ${s.rig.worker}` : `หยุด · ${s.rig.worker}`;

  $('#kHash').textContent = fmtHash(s.stats.total);
  $('#kAlgo').textContent = s.stats.algo ? `${s.stats.algo} · ${s.stats.pool}` : (s.fs ? `${s.fs.algo} · ${s.fs.pool}` : '—');
  $('#kAcc').textContent = s.stats.accepted; $('#kRej').textContent = s.stats.rejected;
  const tot = s.stats.accepted + s.stats.rejected;
  $('#kRatio').textContent = tot ? `ยอมรับ ${(s.stats.accepted / tot * 100).toFixed(1)}%` : '—';
  $('#kPower').textContent = `${Math.round(s.power)} W`;
  $('#kEff').textContent = s.power && s.stats.total ? `${fmtHash(s.stats.total / s.power).replace('/s', '/s/W')}` : '—';
  $('#kUp').textContent = on && s.miner.started_at ? fmtDur(Date.now() / 1000 - s.miner.started_at) : '—';
  $('#kRestarts').textContent = `รีสตาร์ท ${s.miner.restarts} ครั้ง · โปรแกรมเปิด ${fmtDur(s.rig.uptime)}`;
  $('#fsLine').textContent = s.fs ? `Flight sheet: ${s.fs.name}${s.fs.coin ? ' (' + s.fs.coin + ')' : ''}` : 'ยังไม่เลือก flight sheet';

  // หน้าที่ของการ์ด: ไม่วาด select ใหม่ระหว่างผู้ใช้กำลังเลือก (refresh ทุก 3 วินาทีจะปิด dropdown)
  if (document.activeElement && document.activeElement.classList.contains('role')) return renderRest(s, on);
  const roleSel = g => `<select class="role role-${esc(g.role)}" data-bus="${esc(g.pci_bus_id)}" aria-label="หน้าที่ของ GPU${g.index}">${
    Object.entries(s.ai.roles).map(([k, v]) => `<option value="${k}"${k === g.role ? ' selected' : ''}>${esc(v)}</option>`).join('')}</select>`;
  $('#gpuRows').innerHTML = s.gpus.length ? s.gpus.map(g => `<tr>
    <td>${g.index}</td><td>${esc(g.name)}<div class="muted small">${esc(g.pci_bus_id.replace(/^0+/, ''))}</div></td>
    ${win ? `<td>${roleSel(g)}</td>` : ''}
    <td class="r hr">${on && g.role !== 'ai' ? fmtHash(g.hashrate) : '—'}</td>
    <td class="r ${tclass(g.temperature_gpu)}">${n0(g.temperature_gpu)}°</td>
    <td class="r">${n0(g.fan_speed)}%</td>
    <td class="r">${n0(g.power_draw)} / ${n0(g.power_limit)} W</td>
    <td class="r">${n0(g.clocks_gr)}</td><td class="r">${n0(g.clocks_mem)}</td>
    <td class="r">${n0(g.utilization_gpu)}%</td>
    <td class="r">${n0(g.memory_used)} / ${n0(g.memory_total)} MB</td></tr>`).join('')
    : '<tr><td colspan="${win ? 11 : 10}" class="muted">ไม่พบ GPU NVIDIA (ต้องมีไดรเวอร์และ nvidia-smi)</td></tr>';
  renderRest(s, on);
}

// แผนผังการ์ด (31/12/2026): เรียงตาม PCI bus = ช่องจาก CPU ออกไป · ใบที่หลุดยังอยู่ในช่องเดิมเป็นสีแดง
// ช่องการ์ดหนึ่งเครื่อง → HTML (ใช้ทั้งเครื่องนี้และทุกเครื่องในฟาร์ม) · rig = farm id ของเครื่องลูก ('' = เครื่องนี้)
function slotsHtml(L, o) {
  const finding = o.identify && o.identify.left > 0 ? o.identify : null;
  return L.length ? L.map((g, i) => {
    const cls = g.lost ? 'lost' : g.temp >= 80 ? 'hot' : '';
    const me = finding && finding.bus === g.bus;
    const body = g.lost
      ? `<div class="slot-state">${g.missing ? 'ไม่พบ' : 'หลุด'}</div><div class="slot-why" title="${esc(g.why)}">${esc(g.why || 'nvidia-smi ติดต่อการ์ดใบนี้ไม่ได้')}</div>`
        + (g.missing && o.rig ? `<button class="btn small" data-forget="${esc(g.bus)}" data-rig="${esc(o.rig)}" title="กดเมื่อถอดการ์ดใบนี้ออกจากเครื่องแล้วโดยตั้งใจ">ลืมใบนี้ (ถอดออกแล้ว)</button>` : '')
      : `<div class="slot-stats"><span class="${tclass(g.temp)}">${n0(g.temp)}°</span><span>พัดลม ${n0(g.fan)}%</span><span>${n0(g.power)} W</span></div>`
        + `<div class="slot-hr">${o.running && g.role !== 'ai' && g.hashrate ? fmtHash(g.hashrate) : '—'}</div>`;
    const find = o.canFind && !g.lost
      ? `<button class="btn small" data-find="${esc(g.bus)}" data-rig="${esc(o.rig || '')}"${finding ? ' disabled' : ''}>${me ? `🌀 กำลังหมุน… ${finding.left} วิ` : '🔍 หาการ์ดใบนี้'}</button>` : '';
    return `<div class="slot ${cls}${me ? ' finding' : ''}">
      <div class="slot-pos"><span>ช่อง ${i + 1}</span><span>${i === 0 ? 'ใกล้ CPU' : i === L.length - 1 ? 'ไกล CPU' : ''}</span></div>
      <div class="slot-fans" aria-hidden="true"><i></i><i></i></div>
      <div class="slot-name">${esc(g.name)}</div>
      <div class="slot-pci">PCI ${esc(g.bus)}${g.index != null ? ` · GPU${g.index}` : ''}</div>
      ${body}${find}</div>`;
  }).join('') : '<div class="muted">ไม่พบ GPU NVIDIA</div>';
}
// ✨ AI ตั้ง OC อัตโนมัติ (31/12/2026): เดิมอยู่ท้ายแถวในแท็บฟาร์ม ล้นจอบนมือถือ → มีที่หัวแผนผังและข้างชื่อเครื่องด้วย
function aiButton(r, cls = 'btn small auto') {
  const t = farmTune[r.id];
  if (t?.running) return `<button class="${cls}" disabled>✨ กำลังตั้งค่า… ${Math.round((t.progress || 0) * 100)}%</button>`;
  if (r.state === 'no_fs') return `<button class="${cls}" data-setup="${esc(r.id)}" title="ส่ง flight sheet + กระเป๋าของเครื่องแม่ → เปิด autofan → ✨ AI ตั้ง OC ให้ในคลิกเดียว">✨ AI ตั้งให้พร้อมขุด (flight sheet + OC)</button>`;
  return `<button class="${cls}" data-ai="${esc(r.id)}" title="ตั้งค่าทีละการ์ด → ทดสอบเสถียร 4 นาที → จูนประหยัดไฟ ~10 นาที · ไม่ผ่าน = คืนค่าเดิม">✨ AI ตั้ง OC อัตโนมัติ</button>`;
}
function tuneLine(id) {
  const t = farmTune[id];
  if (!t || !(t.running || t.result)) return '';
  const pct = Math.round((t.progress || 0) * 100), cls = t.running ? 'run' : t.result === 'ok' ? 'ok' : 'fail';
  return `<div class="tuneline updrow ${cls}"><div class="upd"><div class="upd-bar"><i style="width:${t.running ? pct : 100}%"></i></div>
    <span class="upd-pct">${t.running ? pct + '%' : t.result === 'ok' ? '✅' : '❌'}</span><span class="upd-text">✨ ${esc(t.phase || t.message || '')}</span></div></div>`;
}
const layoutSummary = L => {
  const lost = L.filter(g => g.lost).length, hot = L.filter(g => !g.lost && g.temp >= 80).length;
  return lost ? ['bad', `⚠ การ์ดหลุด ${lost} ใบ`] : hot ? ['t-warm', `ร้อน ≥80° ${hot} ใบ`] : L.length ? ['muted', `${L.length} ใบ · ปกติ`] : ['muted', ''];
};
// แผนผังการ์ด (31/12/2026): เรียงตาม PCI bus = ช่องจาก CPU ออกไป · ใบที่หลุดยังอยู่ในช่องเดิมเป็นสีแดง
function renderLayout(s) {
  const L = s.layout || [], box = $('#slots');
  if (!box) return;
  const [c, t] = layoutSummary(L), info = $('#layoutInfo');
  info.textContent = t; info.className = c;
  box.innerHTML = slotsHtml(L, { canFind: (s.rig.platform || 'windows') !== 'windows' && s.rig.admin,
    identify: s.identify, running: s.miner.running, rig: '' });
}
// แผนผังทุกเครื่องในฟาร์ม (เฉพาะหน้าเครื่องแม่ · ถามทุก 10 วิ ตอนเปิดแท็บภาพรวม)
const FARM_STATE_TXT = { mining: ['on', 'กำลังขุด'], waiting: ['wait', 'พักขุด'], stopped: ['off', 'หยุด'], hot: ['off', 'ร้อนเกิน · หยุด'], no_fs: ['off', 'ยังไม่เลือก flight sheet'] };
async function loadFarmLayouts() {
  const panel = $('#farmLayoutPanel');
  if (!panel || RIG_VIEW || currentTab !== 'overview') return;
  let j;
  try { j = await api('/api/farm/layouts'); } catch { return; }
  const others = (j.rows || []).filter(r => !r.self);
  await pollTunes(others);
  panel.hidden = !others.length;
  if (!others.length) return;
  const lostRigs = others.filter(r => (r.layout || []).some(g => g.lost)).length;
  $('#farmLayoutInfo').textContent = `${others.length} เครื่อง` + (lostRigs ? ` · มีการ์ดหลุด ${lostRigs} เครื่อง` : '');
  $('#farmLayoutInfo').className = lostRigs ? 'bad' : 'muted';
  $('#farmLayouts').innerHTML = others.map(r => {
    const [bc, bt] = !r.online ? ['off', 'ออฟไลน์'] : (FARM_STATE_TXT[r.state] || ['off', r.state || '—']);
    const [sc, st] = layoutSummary(r.layout || []);
    const url = `${ROOT}rig/${encodeURIComponent(r.id)}/`;
    return `<div class="rigmap">
      <div class="rigmap-h"><a href="${esc(url)}" class="rigmap-name">${esc(r.worker)}</a><span class="badge ${bc}">${esc(bt)}</span>
        <span class="muted small">${esc(r.ip)} · ${esc(r.platform === 'usb' ? 'แฟลช' : r.platform || '')}</span><span class="${sc} small">${esc(st)}</span>
        ${r.old ? (r.ver ? '<span class="chip bad small" title="โปรแกรมรุ่นนี้ยังไม่ส่งการ์ดที่หลุด/ปุ่มหาการ์ด — กด ⬆ ในแท็บฟาร์มเพื่ออัปเดต">⬆ โปรแกรมรุ่นเก่า · อัปเดตในแท็บฟาร์ม</span>'
          : '<span class="chip bad small" title="แฟลชรุ่นนี้ไม่มีระบบอัปเดตจากเครื่องแม่ — เขียนแฟลชรุ่นใหม่ 1 ครั้ง">📀 แฟลชรุ่นเก่า · ต้องเขียนแฟลชใหม่</span>') : ''}
        ${r.online && !r.error && j.parent ? aiButton(r) : ''}
        <a href="${esc(url)}" class="rigmap-open small">เปิดหน้าเครื่อง →</a></div>
      ${tuneLine(r.id)}
      ${r.error ? `<div class="alert warn rigmap-err">${esc(r.error)}</div>` : `<div class="slots">${slotsHtml(r.layout || [], { canFind: r.can_find, identify: r.identify, running: r.running, rig: r.id })}</div>`}
    </div>`;
  }).join('');
}
document.addEventListener('click', async e => {   // เครื่องที่ยังไม่มี flight sheet: ปุ่มเดียวตั้งให้พร้อมขุด (กฎเหล็ก: กระเป๋า = เครื่องแม่)
  const b = e.target.closest('[data-setup]'); if (!b) return;
  const id = b.dataset.setup;
  b.disabled = true; b.textContent = '⏳ กำลังตั้ง flight sheet + autofan…';
  farmTune[id] = { running: true, phase: 'ส่ง flight sheet ของเครื่องแม่ + เปิด autofan…', progress: 0.02 };
  try {
    const r = await api('/api/farm/setup', { id });
    farmTune[id] = { running: true, phase: r.ai?.from_library ? 'เริ่ม ✨ AI (ใช้ค่าจากคลังฟาร์ม)' : 'เริ่ม ✨ AI (สูตร Auto set)', progress: 0.05 };
    toast(`✅ ตั้ง "${r.fs}" แล้ว · ${r.push} · ✨ AI กำลังตั้ง OC — ดูความคืบหน้าใต้ชื่อเครื่อง`);
  } catch (err) {
    delete farmTune[id];
    toast(err.message, true);
  }
  loadFarm(); loadFarmLayouts();
});
document.addEventListener('click', async e => {
  const f = e.target.closest('[data-forget]'); if (!f) return;
  f.disabled = true;
  try { await api('/api/farm/forget_slot', { rig: f.dataset.rig, bus: f.dataset.forget }); toast('ลืมการ์ดใบนี้แล้ว'); loadFarmLayouts(); }
  catch (err) { toast(err.message, true); f.disabled = false; }
});
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-find]'); if (!b) return;
  b.disabled = true;
  const pre = b.dataset.rig ? `rig/${b.dataset.rig}/` : '';
  try {
    await api(`${pre}api/gpu/identify`, { bus: b.dataset.find });
    toast('พัดลมใบนี้หมุน 100% ใบอื่นช้าสุด 30 วินาที — ดูที่เครื่องว่าใบไหนดังที่สุด');
    pre ? setTimeout(loadFarmLayouts, 1500) : refresh();
  } catch (err) { toast(err.message, true); b.disabled = false; }
});
document.addEventListener('click', e => {   // ป้าย "การ์ดหลุด" ของเครื่องนี้ในแท็บฟาร์ม → ไปที่แผนผังการ์ด
  const a = e.target.closest('[data-goto]'); if (!a) return;
  e.preventDefault();
  $(`#tabs button[data-tab="${CSS.escape(a.dataset.goto)}"]`)?.click();
  $('#layoutPanel')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
});

function renderRest(s, on) {
  renderLayout(s);
  $('#events').innerHTML = s.events.map(e => `<li class="${esc(e.level)}"><time>${new Date(e.t * 1000).toLocaleTimeString('th-TH')}</time>${esc(e.msg)}</li>`).join('') || '<li class="muted">ยังไม่มีเหตุการณ์</li>';

  const alerts = [];
  if (!s.miner.installed && s.fs && s.fs.miner === 'srbminer') alerts.push(['warn', 'ยังไม่ได้ติดตั้ง SRBMiner-Multi — ไปที่แท็บ "ตั้งค่า" แล้วกดติดตั้ง']);
  if (s.miner.critical_stop) alerts.push(['danger', 'หยุดขุดอัตโนมัติเพราะ GPU ร้อนเกิน CRITICAL_TEMP']);
  if (s.ai.busy) alerts.push(['info', `🤖 ${s.ai.busy} — การ์ดแบบ "แบ่งเวลา" พักขุดให้ AI ใช้ก่อน`]);
  else if (s.miner.wanted && s.miner.role_stopped && s.ai.resume_in) alerts.push(['info', `AI ว่างแล้ว — กลับมาขุดใน ${s.ai.resume_in} วินาที`]);
  else if (s.miner.wanted && s.miner.role_stopped) alerts.push(['info', 'ไม่มีการ์ดที่ตั้งให้ขุด (ทุกใบเป็น 🤖 AI) — เปลี่ยนหน้าที่ในตาราง GPU']);
  if (s.watchdog.low_since) alerts.push(['warn', `Hashrate ต่ำกว่าเกณฑ์ watchdog มา ${fmtDur(Date.now() / 1000 - s.watchdog.low_since)}`]);
  if (on && !s.stats.ok && s.miner.started_at && Date.now() / 1000 - s.miner.started_at > 30) alerts.push(['warn', 'ยังอ่านสถิติจาก API ของ miner ไม่ได้ (ดูแท็บ Miner Log)']);
  $('#alerts').innerHTML = alerts.map(([c, m]) => `<div class="alert ${c}">${esc(m)}</div>`).join('');

  $('#installInfo').innerHTML = s.miner.installed ? `ติดตั้งแล้ว: <code>${esc(s.miner.installed)}</code>` : 'ยังไม่ได้ติดตั้ง SRBMiner-Multi';
  $('#dlMsg').textContent = s.miner.download.msg || '';
  $('#installBtn').disabled = s.miner.download.busy;
  $('#adminNote').textContent = s.rig.oc_ready ? '' : (s.rig.platform || 'windows') === 'windows'
    ? '⚠ ยังตั้ง OC ไม่ได้ — รัน setup-oc-task.bat แบบ Run as administrator (ครั้งเดียว)' : '⚠ ยังตั้ง OC ไม่ได้ — ต้องรันโปรแกรมด้วยสิทธิ์ root';
}

async function refresh() {
  try { state = await api('/api/state'); render(); } catch (e) { $('#alerts').innerHTML = `<div class="alert danger">เชื่อมต่อโปรแกรมไม่ได้: ${esc(e.message)}</div>`; }
}

// ---------- chart ----------
async function drawChart() {
  let h; try { h = await api('/api/history'); } catch { return; }
  const c = $('#chart'), dpr = devicePixelRatio || 1, w = c.clientWidth - 16, H = 180;
  c.width = w * dpr; c.height = H * dpr; c.style.height = H + 'px';
  const x = c.getContext('2d'); x.scale(dpr, dpr); x.clearRect(0, 0, w, H);
  const css = getComputedStyle(document.documentElement);
  x.strokeStyle = css.getPropertyValue('--line'); x.fillStyle = css.getPropertyValue('--muted'); x.font = '11px Segoe UI';
  if (h.length < 2) { x.fillText('ยังไม่มีข้อมูล (เก็บทุก 10 วินาที)', 10, H / 2); $('#chartInfo').textContent = ''; return; }
  const max = Math.max(...h.map(p => p[1]), 1) * 1.15, t0 = h[0][0], t1 = h[h.length - 1][0], pad = 22;
  for (let i = 0; i <= 3; i++) { const y = pad + (H - pad * 2) * i / 3; x.beginPath(); x.moveTo(0, y); x.lineTo(w, y); x.stroke(); x.fillText(fmtHash(max * (1 - i / 3)), 4, y - 3); }
  const px = t => (t - t0) / Math.max(1, t1 - t0) * w, py = v => pad + (H - pad * 2) * (1 - v / max);
  const acc = css.getPropertyValue('--accent').trim();
  x.beginPath(); h.forEach((p, i) => i ? x.lineTo(px(p[0]), py(p[1])) : x.moveTo(px(p[0]), py(p[1])));
  x.strokeStyle = acc; x.lineWidth = 2; x.stroke();
  x.lineTo(px(t1), H - pad); x.lineTo(0, H - pad); x.closePath(); x.globalAlpha = .12; x.fillStyle = acc; x.fill(); x.globalAlpha = 1;
  const vals = h.map(p => p[1]).filter(v => v > 0);
  $('#chartInfo').textContent = vals.length ? `เฉลี่ย ${fmtHash(vals.reduce((a, b) => a + b, 0) / vals.length)} · ${fmtDur(t1 - t0)}` : fmtDur(t1 - t0);
}

// ---------- flight sheets ----------
async function loadFs() {
  fsList = await api('/api/flightsheets');
  $('#fsRows').innerHTML = fsList.items.map(f => `<tr>
    <td class="star">${f.id === fsList.active ? '<span class="active-fs" title="กำลังใช้">★</span>' : ''}</td>
    <td class="fs-name">${esc(f.name)}</td><td data-l="เหรียญ">${esc(f.coin)}</td><td data-l="Miner">${esc(f.miner)}</td><td data-l="Algo">${esc(f.algo)}</td>
    <td class="trunc" data-l="Pool">${esc(f.pool)}</td><td class="trunc" data-l="Wallet" title="${esc(f.wallet_resolved || f.wallet)}">${walletLabel(f)}</td>
    <td class="row acts">${f.id === fsList.active ? '<span class="badge on">🚀 กำลังใช้งาน</span>' : `<button class="btn small green rocket" data-apply="${esc(f.id)}" title="สั่งให้ rig ใช้ flight sheet นี้">🚀 ใช้งาน</button>`}
      <button class="btn small" data-edit="${esc(f.id)}">แก้ไข</button>
      <button class="btn small" data-copy="${esc(f.id)}">คัดลอก</button>
      <button class="btn small red" data-del="${esc(f.id)}">ลบ</button></td></tr>`).join('')
    || '<tr><td colspan="8" class="muted">ยังไม่มี flight sheet</td></tr>';
}
$('#fsRows').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  try {
    if (b.dataset.apply) {
      const f = fsList.items.find(x => x.id === b.dataset.apply);
      if (!confirm(`🚀 ใช้ flight sheet "${f.name}"?\n\nWallet: ${f.wallet_resolved || f.wallet}\nPool: ${f.pool}\n\nminer จะรีสตาร์ทและขุดเข้า wallet นี้`)) return;
      b.disabled = true; b.textContent = '🚀 กำลังสลับ…';
      await api('/api/fs/apply', { id: b.dataset.apply }); toast('🚀 สลับ flight sheet แล้ว — miner กำลังเริ่มใหม่');
    }
    if (b.dataset.del) { if (!confirm('ลบ flight sheet นี้?')) return; await api('/api/fs/delete', { id: b.dataset.del }); }
    if (b.dataset.edit) return openFs(fsList.items.find(f => f.id === b.dataset.edit));
    if (b.dataset.copy) {
      const src = fsList.items.find(f => f.id === b.dataset.copy);
      return openFs({ ...src, id: '', name: `${src.name} (สำเนา)`, source: undefined });
    }
    loadFs(); refresh();
  } catch (err) { toast(err.message, true); }
});
function walletLabel(f) {
  const w = (fsList.wallets || []).find(x => x.id === f.wallet_id);
  if (f.wallet_id && !w) return '<span class="bad">⚠ wallet ถูกลบ</span>';
  const addr = f.wallet_resolved || f.wallet;
  return w ? `<b>${esc(w.name)}</b> <span class="muted">${esc(addr)}</span>` : esc(addr);
}
function fillWalletSelect(f) {
  const sel = $('#fsWalletSel'), coin = (f.coin || '').toUpperCase();
  const ws = [...(fsList.wallets || [])].sort((a, b) => (b.coin === coin) - (a.coin === coin) || a.coin.localeCompare(b.coin));
  sel.innerHTML = '<option value="">— พิมพ์ address เอง —</option>' +
    ws.map(w => `<option value="${esc(w.id)}">${esc(w.coin)} · ${esc(w.name)} · ${esc(short(w.address))}</option>`).join('');
  sel.value = f.wallet_id && ws.some(w => w.id === f.wallet_id) ? f.wallet_id : '';
}
const short = a => a.length > 22 ? `${a.slice(0, 10)}…${a.slice(-8)}` : a;
function fsWalletPreview() {
  const form = $('#fsForm'), w = (fsList.wallets || []).find(x => x.id === form.wallet_id.value);
  const worker = state?.rig?.worker || 'worker';
  let tpl = form.wallet.value, msg = '';
  if (w) {
    msg = `ขุดเข้า: <code>${esc(tpl.replaceAll('%WAL%', w.address).replaceAll('%WORKER_NAME%', worker))}</code>`;
    const coin = form.coin.value.trim().toUpperCase();
    if (coin && w.coin !== coin) msg += ` <span class="bad">⚠ wallet นี้เป็นเหรียญ ${esc(w.coin)} แต่ flight sheet เป็น ${esc(coin)}</span>`;
  } else if (tpl.includes('%WAL%')) msg = '<span class="bad">⚠ Template มี %WAL% — ต้องเลือก wallet</span>';
  $('#fsWalletPreview').innerHTML = msg;
}
$('#fsWalletSel').addEventListener('change', () => {
  const form = $('#fsForm'), tpl = form.wallet.value;
  if (form.wallet_id.value) {
    if (!tpl.includes('%WAL%')) form.wallet.value = '%WAL%' + (tpl.includes('.') ? tpl.slice(tpl.lastIndexOf('.')) : '.%WORKER_NAME%');
  } else if (tpl.includes('%WAL%')) form.wallet.value = tpl.replace('%WAL%', '');
  fsWalletPreview();
});
['input', 'change'].forEach(ev => $('#fsForm').addEventListener(ev, e => { if (['wallet', 'coin'].includes(e.target.name)) fsWalletPreview(); }));

function openFs(f) {
  const form = $('#fsForm'); form.reset();
  f = f || { miner: 'srbminer', password: 'x' };
  fillWalletSelect(f);
  for (const el of form.elements) if (el.name && el.name !== 'wallet_id') el.value = f[el.name] ?? '';
  fsWalletPreview();
  $('#fsEditTitle').textContent = f.id ? `แก้ไข: ${f.name}` : f.name ? 'คัดลอก Flight Sheet (แก้แล้วกดบันทึก = สร้างใหม่)' : 'สร้าง Flight Sheet ใหม่';
  $('#fsEditor').hidden = false; toggleCustom(); $('#fsEditor').scrollIntoView({ behavior: 'smooth' });
}
const toggleCustom = () => $$('.custom-only').forEach(el => el.hidden = $('#fsForm').miner.value !== 'custom');
$('#fsForm').miner.addEventListener('change', toggleCustom);
$('#fsNew').onclick = () => openFs();
$('#fsCancel').onclick = () => $('#fsEditor').hidden = true;
$('#fsForm').addEventListener('submit', async e => {
  e.preventDefault();
  try { await api('/api/fs/save', Object.fromEntries(new FormData(e.target))); toast('บันทึกแล้ว'); $('#fsEditor').hidden = true; loadFs(); }
  catch (err) { toast(err.message, true); }
});

// ---------- wallets ----------
let wItems = [], wFilter = '';
const ADDR_RULES = {
  EPIC: [/^es[0-9A-Za-z]{50}(@[A-Za-z0-9.-]+)?$/, 'Epic Cash ต้องเป็น Epicbox address ขึ้นต้นด้วย "es" ยาว 52 ตัวอักษร (อาจตามด้วย @epicbox… ได้) — ที่อยู่ 0x… เป็นโทเคน ERC20 คนละเหรียญ ห้ามใช้'],
  PRL: [/^prl1[0-9a-z]{20,}$/, 'PRL address ต้องขึ้นต้นด้วย "prl1"'],
  ETH: [/^0x[0-9a-fA-F]{40}$/, 'ETH address ต้องเป็น 0x + 40 ตัว'],
  ETC: [/^0x[0-9a-fA-F]{40}$/, 'ETC address ต้องเป็น 0x + 40 ตัว'],
};
function addrProblem(coin, addr) {
  const r = ADDR_RULES[(coin || '').trim().toUpperCase()];
  return r && addr && !r[0].test(addr.trim()) ? r[1] : '';
}
async function loadWallets() {
  try { wItems = (await api('/api/wallets')).items; } catch (e) { return toast(e.message, true); }
  const counts = {};
  wItems.forEach(w => counts[w.coin] = (counts[w.coin] || 0) + 1);
  const coins = Object.keys(counts).sort();
  if (wFilter && !counts[wFilter]) wFilter = '';
  $('#wChips').innerHTML = coins.length > 1 ? [`<button class="chip ${wFilter ? '' : 'on'}" data-coin="">ทั้งหมด ${wItems.length}</button>`,
    ...coins.map(c => `<button class="chip ${wFilter === c ? 'on' : ''}" data-coin="${esc(c)}">${esc(c)} <span class="muted">${counts[c]}</span></button>`)].join('') : '';
  $('#coinList').innerHTML = [...new Set([...coins, 'EPIC', 'PRL', 'ETC', 'ERG', 'ALPH', 'KAS', 'RVN'])].map(c => `<option value="${esc(c)}">`).join('');
  const list = wItems.filter(w => !wFilter || w.coin === wFilter);
  $('#wList').innerHTML = list.map(w => {
    const bad = addrProblem(w.coin, w.address);
    return `<div class="wallet ${bad ? 'invalid' : ''}">
      <div class="w-head"><span class="coin-tag">${esc(w.coin)}</span><b>${esc(w.name)}</b>
        <span class="w-acts"><button class="btn small" data-wcopy="${esc(w.id)}" title="คัดลอก address">📋</button>
        <button class="btn small" data-wedit="${esc(w.id)}">แก้ไข</button>
        <button class="btn small red" data-wdel="${esc(w.id)}">ลบ</button></span></div>
      <div class="w-addr">${esc(w.address)}</div>
      ${bad ? `<div class="bad small">⚠ ${esc(bad)}</div>` : ''}
      <div class="muted small">${w.used_by.length ? 'ใช้ใน flight sheet: ' + w.used_by.map(esc).join(', ') : 'ยังไม่มี flight sheet ใช้'}</div>
    </div>`;
  }).join('') || '<div class="muted" style="padding:14px">ยังไม่มี wallet — กด "+ เพิ่ม Wallet"</div>';
}
$('#wChips').addEventListener('click', e => { const b = e.target.closest('[data-coin]'); if (b) { wFilter = b.dataset.coin; loadWallets(); } });
$('#wList').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  const w = wItems.find(x => x.id === (b.dataset.wedit || b.dataset.wdel || b.dataset.wcopy));
  if (!w) return;
  try {
    if (b.dataset.wcopy) { await navigator.clipboard.writeText(w.address); return toast('คัดลอก address แล้ว'); }
    if (b.dataset.wedit) return openWallet(w);
    if (b.dataset.wdel) {
      if (!confirm(`ลบ wallet "${w.name}" (${w.coin})?`)) return;
      await api('/api/wallet/delete', { id: w.id }); toast('ลบแล้ว'); loadWallets();
    }
  } catch (err) { toast(err.message, true); }
});
function openWallet(w) {
  const form = $('#wForm'); form.reset();
  w = w || { coin: wFilter };
  for (const el of form.elements) if (el.name) el.value = w[el.name] ?? '';
  $('#wEditTitle').textContent = w.id ? `แก้ไข Wallet: ${w.name}` : 'เพิ่ม Wallet';
  wCheck(); $('#wEditor').hidden = false; $('#wEditor').scrollIntoView({ behavior: 'smooth' });
}
function wCheck() {
  const f = $('#wForm'), p = addrProblem(f.coin.value, f.address.value);
  const used = wItems.find(x => x.id === f.id.value)?.used_by || [];
  $('#wCheck').innerHTML = (p ? `<span class="bad">⚠ ${esc(p)}</span><br>` : '') +
    (used.length ? `แก้แล้วจะมีผลกับ flight sheet: ${used.map(esc).join(', ')} (ถ้ากำลังขุดอยู่ miner จะรีสตาร์ทเอง)` : '');
}
$('#wForm').addEventListener('input', wCheck);
$('#wNew').onclick = () => openWallet();
$('#wCancel').onclick = () => $('#wEditor').hidden = true;
$('#wForm').addEventListener('submit', async e => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const p = addrProblem(data.coin, data.address);
  if (p && !confirm(`⚠ ${p}\n\nบันทึกต่อหรือไม่?`)) return;
  try { await api('/api/wallet/save', data); toast('บันทึก wallet แล้ว'); $('#wEditor').hidden = true; loadWallets(); refresh(); }
  catch (err) { toast(err.message, true); }
});

// ---------- config forms ----------
async function loadConfig() {
  const c = await api('/api/config');
  if (currentTab === 'oc') { await loadOc(); pollAutotest(); }
  const wd = $('#wdForm');
  wd.WD_ENABLED.checked = c.rig.WD_ENABLED === '1';
  wd.WD_MINER.value = c.rig.WD_MINER || ''; wd.WD_REBOOT.value = c.rig.WD_REBOOT || '';
  wd.CRITICAL_TEMP.value = c.autofan.CRITICAL_TEMP || '';
  wd.AF_ENABLED.checked = c.autofan.ENABLED === '1'; wd.TARGET_TEMP.value = c.autofan.TARGET_TEMP || '';
  wd.MIN_FAN.value = c.autofan.MIN_FAN || ''; wd.MAX_FAN.value = c.autofan.MAX_FAN || '';
  wd.wd_minhash.value = c.settings.wd_minhash || 0; wd.wd_minhash_unit.value = c.settings.wd_minhash_unit || 'MH';
  wd.wd_reboot_enabled.checked = !!c.settings.wd_reboot_enabled; wd.wd_restart_on_crash.checked = !!c.settings.wd_restart_on_crash;
  const st = $('#setForm');
  st.worker.value = c.rig.WORKER_NAME || ''; st.autostart_miner.checked = !!c.settings.autostart_miner;
  st.apply_oc_on_start.checked = !!c.settings.apply_oc_on_start; st.lan.checked = c.settings.host !== '127.0.0.1';
  st.web_password.value = c.settings.web_password || '';
  $('#cmdline').textContent = c.miner_cmd.length ? 'คำสั่งล่าสุด: ' + c.miner_cmd.join(' ') : '';
}
// ตาราง OC ต่อการ์ดแบบ HiveOS — nvidia-oc.conf เก็บค่าคั่นช่องว่าง (ค่าที่ i = GPU i)
const OC_COLS = [['CLOCK', true], ['LCLOCK', false], ['MEM', true], ['LMEM', false], ['FAN', true], ['PLIMIT', false]];
// คอลัมน์สีเทา = Windows ตั้งเองไม่ได้ (ต้องใช้ Afterburner) · Linux ตั้งได้ทุกช่องผ่าน NVML
const naCls = na => na && (state?.rig?.platform || 'windows') === 'windows' ? 'na' : '';
function renderOc(oc) {
  const gpus = state?.gpus?.length ? state.gpus : [{ index: 0, name: 'GPU 0' }];
  const val = (k, i) => { const v = String(oc[k] || '').split(/\s+/).filter(Boolean); return v.length ? (v[i] ?? v[v.length - 1]) : ''; };
  const cell = (k, na, i, v) => {
    const g = gpus[i] || {};
    const ph = k === 'PLIMIT' && g.power_min_limit ? `${Math.round(g.power_min_limit)}–${Math.round(g.power_max_limit)}` : '';
    return `<td class="${naCls(na)}"><input data-k="${k}" data-i="${i}" value="${esc(v)}" placeholder="${ph}" inputmode="numeric"></td>`;
  };
  let html = gpus.length > 1 ? `<tr class="all"><td><b>ทุกการ์ด</b></td>${OC_COLS.map(([k, na]) => `<td class="${naCls(na)}"><input data-all="${k}" inputmode="numeric"></td>`).join('')}</tr>` : '';
  html += gpus.map((g, i) => `<tr><td>${g.index} <span class="muted small">${esc(g.name.replace('NVIDIA GeForce ', ''))}</span></td>${OC_COLS.map(([k, na]) => cell(k, na, i, val(k, i))).join('')}</tr>`).join('');
  $('#ocRows').innerHTML = html;
}
$('#ocRows').addEventListener('input', e => {
  const k = e.target.dataset.all; if (!k) return;
  $$(`#ocRows input[data-k="${k}"]`).forEach(inp => inp.value = e.target.value);
});
function ocData() {
  const out = {};
  for (const [k] of OC_COLS) {
    const vals = $$(`#ocRows input[data-k="${k}"]`).map(i => i.value.trim());
    const filled = vals.some(Boolean);
    out[k] = !filled ? '' : vals.every(v => v === vals[0]) ? vals[0] : vals.map(v => v || '0').join(' ');
  }
  return out;
}
// ---------- OC profiles ต่อเหรียญ ----------
let ocP = { items: [], for_active: 'default', applied: null, coins: [] }, ocSel = 'default', ocDraft = null;
async function loadOc(selectCoin) {
  try { ocP = await api('/api/oc/profiles'); } catch (e) { return toast(e.message, true); }
  if (selectCoin) ocSel = ocP.items.find(p => p.coin === selectCoin)?.id || ocSel;
  if (!ocDraft && !ocP.items.some(p => p.id === ocSel)) ocSel = 'default';
  renderOcProfiles();
}
function renderOcProfiles() {
  const chip = p => {
    const tags = [p.id === ocP.for_active ? '⛏' : '', p.id === ocP.applied ? '✓' : ''].join('');
    return `<button type="button" class="chip ${!ocDraft && p.id === ocSel ? 'on' : ''}" data-oc="${esc(p.id)}">${esc(p.coin || p.name)}${tags ? ` <span class="muted">${tags}</span>` : ''}</button>`;
  };
  $('#ocChips').innerHTML = ocP.items.map(chip).join('') + (ocDraft ? '<button type="button" class="chip on">+ ใหม่</button>' : '');
  $('#ocCoinList').innerHTML = ocP.coins.map(c => `<option value="${esc(c)}">`).join('');
  const p = ocDraft || ocP.items.find(x => x.id === ocSel), f = $('#ocForm');
  f.name.value = p.name || ''; f.coin.value = p.coin || '';
  $('#ocCoinLbl').hidden = p.id === 'default';
  $('#ocDel').hidden = !p.id || p.id === 'default';
  const active = ocP.items.find(x => x.id === ocP.for_active);
  const fsCoin = state?.fs?.coin;
  $('#ocInfo').innerHTML = ocDraft ? 'โปรไฟล์ใหม่ — ใส่เหรียญ ปรับค่า แล้วกดบันทึก' :
    (p.id === 'default' ? 'ใช้กับเหรียญที่ยังไม่มีโปรไฟล์ของตัวเอง' : `ใช้อัตโนมัติเมื่อขุด flight sheet เหรียญ <b>${esc(p.coin)}</b>`) +
    ` · ⛏ = โปรไฟล์ของ flight sheet ที่ใช้อยู่${fsCoin ? ` (${esc(fsCoin)} → ${esc(active?.coin || active?.name || '')})` : ''} · ✓ = ค่าที่ตั้งให้การ์ดล่าสุด` +
    (p.id === ocP.applied ? '' : p.id && p.id === ocP.for_active ? ' · <span class="bad">ค่านี้ยังไม่ได้ใช้จริง — กด "บันทึก + ใช้ทันที"</span>' : '');
  renderOc(p);
}
$('#ocChips').addEventListener('click', e => {
  const b = e.target.closest('[data-oc]'); if (!b) return;
  ocDraft = null; ocSel = b.dataset.oc; renderOcProfiles();
  if (!$('#ocTest').disabled) { $('#ocTest').hidden = true; $('#ocAutoBox').hidden = true; }
});
$('#ocNew').onclick = () => {
  const used = new Set(ocP.items.map(p => p.coin));
  const coin = ocP.coins.find(c => !used.has(c)) || '';
  ocDraft = { id: '', name: '', coin, ...ocData() };
  renderOcProfiles(); $('#ocForm').coin.focus();
};
async function saveOc(apply) {
  const f = $('#ocForm'), id = ocDraft ? '' : ocSel, coin = f.coin.value.trim().toUpperCase();
  try {
    await api('/api/oc/profile/save', { id, name: f.name.value, coin, ...ocData(), apply });
    toast(apply ? 'บันทึกและใช้ค่า OC แล้ว — ดูผลในเหตุการณ์' : 'บันทึกโปรไฟล์ OC แล้ว');
    ocDraft = null; await loadOc(id ? null : coin); refresh();
  } catch (err) { toast(err.message, true); }
}
$('#ocForm').addEventListener('submit', e => { e.preventDefault(); saveOc(false); });
$('#ocApply').onclick = () => saveOc(true);
// ---------- Auto set OC ----------
let atTimer = null;
function setOcValues(v) {
  for (const [k, val] of Object.entries(v)) {
    const vals = String(val || '').split(/\s+/).filter(Boolean);
    $$(`#ocRows input[data-k="${k}"]`).forEach((inp, i) => inp.value = vals.length ? (vals[i] ?? vals[vals.length - 1]) : '');
  }
}
$('#ocAuto').onclick = async () => {
  const coin = $('#ocForm').coin.value.trim().toUpperCase();
  const box = $('#ocAutoBox');
  try {
    const r = await api('/api/oc/suggest?coin=' + encodeURIComponent(coin));
    setOcValues(r.values);
    const v = r.values;
    box.className = 'wide autobox'; box.hidden = false;
    box.innerHTML = `<b>✨ ค่าแนะนำสำหรับ ${esc(r.coin || '?')} (${esc(r.algo || 'ไม่รู้จัก algo')})</b> — ${esc(r.gpus.join(', '))}
      <ul><li>Lock Core <b>${esc(v.LCLOCK || 'เดิม')}</b> MHz · Lock Mem <b>${esc(v.LMEM || 'เดิม (ไม่ล็อก)')}</b> · Power Limit <b>${esc(v.PLIMIT)}</b> W</li>
      <li>${esc(r.note)}${r.known ? ' · ใช้ค่าที่ rig นี้ขุดได้จริง' : ''}</li>
      <li>ใส่ในตารางให้แล้ว (ยังไม่ได้บันทึก) — กด <b>🧪 ทดสอบ + ใช้</b> เพื่อทดสอบกับการ์ดจริง ถ้าไม่เสถียรหรือไม่แรงขึ้นจะคืนค่าเดิมให้อัตโนมัติ</li></ul>`;
    $('#ocTest').hidden = false;
  } catch (e) { toast(e.message, true); }
};
$('#ocTest').onclick = async () => {
  const f = $('#ocForm');
  if (ocDraft) return toast('บันทึกโปรไฟล์ใหม่ก่อน แล้วค่อยกดทดสอบ', true);
  if (!confirm('ทดสอบค่า OC นี้กับการ์ดจริงประมาณ 5 นาที?\n\nระหว่างทดสอบห้ามสลับ flight sheet · ถ้า miner ล่ม, error, ร้อนเกิน หรือแรงน้อยกว่าเดิม ระบบจะคืนค่าเดิมให้เอง')) return;
  try {
    await api('/api/oc/autotest', { id: ocSel, name: f.name.value, ...ocData() });
    pollAutotest();
  } catch (e) { toast(e.message, true); }
};
async function pollAutotest() {
  clearTimeout(atTimer);
  let st; try { st = await api('/api/oc/autotest'); } catch { return; }
  if (!st.log) return;
  const box = $('#ocAutoBox');
  box.hidden = false;
  box.className = 'wide autobox ' + (st.result || '');
  box.innerHTML = `<b>${st.running ? '🧪 กำลังทดสอบ…' : st.result === 'ok' ? '✅ ผ่าน' : '❌ ไม่ผ่าน — คืนค่าเดิมแล้ว'}</b> ${esc(st.message || '')}
    <ul>${st.log.map(l => `<li>${esc(l)}</li>`).join('')}</ul>
    ${st.running ? `<div class="bar"><i style="width:${Math.round(st.progress * 100)}%"></i></div>` : ''}`;
  $('#ocTest').disabled = $('#ocAuto').disabled = !!st.running;
  if (st.running) atTimer = setTimeout(pollAutotest, 2000);
  else { $('#ocTest').hidden = true; loadOc(); refresh(); }
}
$('#ocDel').onclick = async () => {
  const p = ocP.items.find(x => x.id === ocSel);
  if (!p || !confirm(`ลบโปรไฟล์ OC "${p.name}"?\nเหรียญ ${p.coin} จะกลับไปใช้ "ค่าเริ่มต้น"`)) return;
  try { await api('/api/oc/profile/delete', { id: p.id }); ocSel = 'default'; loadOc(); } catch (err) { toast(err.message, true); }
};
$('#ocReset').onclick = async () => { try { await api('/api/oc/reset', {}); toast('รีเซ็ต OC แล้ว'); refresh(); } catch (err) { toast(err.message, true); } };
$('#wdForm').addEventListener('submit', async e => {
  e.preventDefault(); const f = e.target;
  try {
    await api('/api/watchdog/save', {
      WD_ENABLED: f.WD_ENABLED.checked ? '1' : '0', WD_MINER: f.WD_MINER.value, WD_REBOOT: f.WD_REBOOT.value,
      CRITICAL_TEMP: f.CRITICAL_TEMP.value,
      ...((state?.rig?.platform || 'windows') !== 'windows' ? { ENABLED: f.AF_ENABLED.checked ? '1' : '0',
        TARGET_TEMP: f.TARGET_TEMP.value, MIN_FAN: f.MIN_FAN.value, MAX_FAN: f.MAX_FAN.value } : {}),
      wd_minhash: +f.wd_minhash.value || 0, wd_minhash_unit: f.wd_minhash_unit.value,
      wd_reboot_enabled: f.wd_reboot_enabled.checked, wd_restart_on_crash: f.wd_restart_on_crash.checked,
    }); toast('บันทึก watchdog แล้ว');
  } catch (err) { toast(err.message, true); }
});
$('#setForm').addEventListener('submit', async e => {
  e.preventDefault(); const f = e.target;
  try {
    await api('/api/settings/save', { worker: f.worker.value, autostart_miner: f.autostart_miner.checked,
      apply_oc_on_start: f.apply_oc_on_start.checked, lan: f.lan.checked, web_password: f.web_password.value });
    toast('บันทึกแล้ว'); refresh();
  } catch (err) { toast(err.message, true); }
});
$('#installBtn').onclick = async () => { try { await api('/api/miner/install', {}); toast('เริ่มดาวน์โหลด…'); refresh(); } catch (err) { toast(err.message, true); } };

// ---------- log ----------
async function loadLog() {
  try {
    const lines = await api('/api/log'), el = $('#log');
    el.textContent = lines.join('\n') || '(ยังไม่มี log — เริ่มขุดก่อน)';
    if ($('#logFollow').checked) el.scrollTop = el.scrollHeight;
  } catch {}
}

if (RIG_VIEW) {
  const bar = document.createElement('div');
  bar.className = 'rigbar';
  bar.innerHTML = `กำลังดูเครื่องลูกผ่านเครื่องแม่ · <a href="${ROOT}#farm">← กลับไปฟาร์ม</a>`;
  document.body.prepend(bar);
}
refresh().then(() => { const t = location.hash.slice(1); if (t) $(`#tabs button[data-tab="${CSS.escape(t)}"]`)?.click(); }); drawChart();
// ---------- ฟาร์ม ----------
const FARM_STATE = { mining: ['on', 'กำลังขุด'], stopped: ['off', 'หยุด'], hot: ['off', 'ร้อนเกิน · หยุด'],
  waiting: ['wait', 'พักขุด'], no_fs: ['wait', 'ยังไม่มี flight sheet'] };
const PLAT = { windows: 'Windows', usb: 'USB', linux: 'Linux' };
let farmLib = null, farmFsLoaded = false, farmRowsLast = [];
// อัปเดตโปรแกรมเครื่องลูก (31/12/2026): แถบความคืบหน้า ส่งไฟล์ → เครื่องลูกรีสตาร์ต → ยืนยันว่ากลับมาออนไลน์ด้วยรุ่นใหม่จริง
const farmUpd = {};   // rig id → {state: run|ok|fail, pct, text, ver, t0, sent}
const UPD_TIMEOUT = 180;   // วินาที: เครื่องไม่กลับมาด้วยรุ่นใหม่ในเวลานี้ = ไม่สำเร็จ
function updChip(r) {
  const u = farmUpd[r.id];
  if (u && u.state === 'run') return `<button class="chip upd-chip running" disabled>⏳ กำลังอัปเดต…</button>`;
  if (u && u.state === 'ok') return `<span class="chip ok">✅ อัปเดตแล้ว</span>`;
  return `<button class="chip bad upd-chip" data-update="${esc(r.id)}" title="โปรแกรมรุ่น ${esc(r.ver)} · เครื่องแม่ ${esc(farmLib.version)} — กดเพื่อส่งรุ่นใหม่ไปติดตั้ง">⬆ มีรุ่นใหม่ · กดอัปเดต</button>`;
}
function updRow(id) {
  const u = farmUpd[id]; if (!u) return '';
  return `<tr class="updrow ${u.state}"><td colspan="11"><div class="upd" id="upd-${esc(id)}">
    <div class="upd-bar"><i style="width:${u.pct}%"></i></div><span class="upd-pct">${Math.round(u.pct)}%</span><span class="upd-text">${esc(u.text)}</span>
    ${u.state !== 'run' ? `<button class="btn small" data-upd-close="${esc(id)}">ปิด</button>` : ''}</div></td></tr>`;
}
function paintUpd(id) {   // ขยับแถบโดยไม่วาดตารางใหม่ทั้งตาราง
  const u = farmUpd[id], el = document.getElementById('upd-' + id);
  if (!u || !el) return;
  el.querySelector('.upd-bar i').style.width = u.pct + '%';
  el.querySelector('.upd-pct').textContent = Math.round(u.pct) + '%';
  el.querySelector('.upd-text').textContent = u.text;
}
async function startUpdate(id) {
  const r0 = farmRowsLast.find(x => x.id === id) || {};
  farmUpd[id] = { state: 'run', pct: 4, text: `กำลังส่งโปรแกรมไปที่ ${r0.worker || id}…`, t0: Date.now() / 1000, oldVer: r0.ver };
  loadFarm();
  try {
    const res = await api('/api/farm/update', { rigs: [id] });
    const x = (res.results || [])[0] || {};
    if (!x.ok) throw new Error(x.msg || 'ส่งไม่สำเร็จ');
    Object.assign(farmUpd[id], { pct: 40, ver: x.version, sent: Date.now() / 1000,
      text: `ติดตั้งไฟล์รุ่น ${x.version} แล้ว · รอเครื่องรีสตาร์ตและกลับมาออนไลน์…` });
  } catch (e) {
    Object.assign(farmUpd[id], { state: 'fail', pct: 100, text: `❌ ไม่สำเร็จ: ${e.message}` });
  }
  loadFarm();
}
setInterval(() => {
  const now = Date.now() / 1000;
  let any = false;
  for (const [id, u] of Object.entries(farmUpd)) {
    if (u.state !== 'run') continue;
    any = true;
    if (!u.sent) {   // ช่วงส่งไฟล์: เครื่องลูกตรวจไฟล์ Python ทั้งชุดก่อนตอบ (~30–60 วิ)
      const el = now - u.t0;
      u.pct = Math.min(36, 4 + el * 0.6);
      u.text = `กำลังส่งไฟล์และให้เครื่องลูกตรวจไฟล์ก่อนติดตั้ง… (${Math.round(el)} วิ)`;
      paintUpd(id); continue;
    }
    const r = farmRowsLast.find(x => x.id === id);
    const back = r && r.online && r.ver === u.ver && (r.seen || 0) > u.sent + 2;
    if (back) {
      Object.assign(u, { state: 'ok', pct: 100, text: `✅ ติดตั้งสำเร็จ — ${r.worker} กลับมาออนไลน์ด้วยรุ่น ${u.ver} แล้ว${r.running ? ' · กำลังขุด' : r.state === 'waiting' ? ' · รอเริ่มขุด' : ''}` });
      toast(`✅ ${r.worker}: อัปเดตเป็นรุ่น ${u.ver} สำเร็จ`);
      loadFarm();
    } else if (now - u.sent > UPD_TIMEOUT) {
      Object.assign(u, { state: 'fail', pct: 100, text: `❌ ${r?.worker || id} ไม่กลับมาด้วยรุ่นใหม่ภายใน ${UPD_TIMEOUT / 60} นาที — กด 🩺 ดู log หรือรีบูตเครื่องนั้น` });
      loadFarm();
    } else {
      const el = now - u.sent;
      u.pct = Math.min(95, 40 + el * 0.9);
      u.text = r && !r.online ? `เครื่องกำลังรีสตาร์ต… (${Math.round(el)} วิ)` : `รอเครื่องกลับมาด้วยรุ่น ${u.ver}… (${Math.round(el)} วิ)`;
      paintUpd(id);
    }
  }
  if (any && Math.round(now) % 2 === 0) loadFarm();   // ระหว่างอัปเดต ถามตารางฟาร์มถี่ขึ้น (ทุก 2 วิ)
}, 1000);
document.addEventListener('click', e => {
  const c = e.target.closest('[data-upd-close]'); if (!c) return;
  delete farmUpd[c.dataset.updClose]; loadFarm();
});
const farmTune = {};   // rig id → สถานะ AI/จูน ล่าสุด
async function loadFarm() {
  let f; try { f = await api('/api/farm'); } catch (e) { return; }
  if (!farmLib) { try { farmLib = await api('/api/farm/library'); } catch { farmLib = { parent: false, items: [] }; } }
  document.body.classList.toggle('is-parent', !!farmLib.parent && !RIG_VIEW);
  const rows = f.rows || [], on = rows.filter(r => r.online);
  farmRowsLast = rows;
  const off = rows.length - on.length, mining = on.filter(r => r.running);
  const badge = $('#farmBadge'); badge.hidden = !off; badge.textContent = off;
  if (currentTab !== 'farm') return;
  const byAlgo = {};  // แรงขุดต่าง algo บวกกันไม่ได้ → รวมแยกตาม algo
  mining.forEach(r => { const k = r.algo || '?'; byAlgo[k] = (byAlgo[k] || 0) + r.hashrate; });
  $('#fmTotal').textContent = rows.length;
  $('#fmGpus').textContent = `${on.reduce((a, r) => a + (r.gpus || 0), 0)} GPU ที่ออนไลน์`;
  $('#fmMining').textContent = mining.length;
  $('#fmHash').textContent = Object.entries(byAlgo).map(([a, h]) => `${fmtHash(h)} ${a}`).join(' · ') || '—';
  $('#fmStopped').textContent = on.length - mining.length;
  $('#fmOffline').textContent = off;
  // 02/01/2027: การ์ดจอทำงานกี่ใบ (เครื่องออนไลน์) · พัก = ไม่ได้ขุด (AI ใช้/เครื่องหยุด) · หลุด = ไดรเวอร์ติดต่อไม่ได้
  const gAll = on.reduce((a, r) => a + (r.gpus || 0), 0);
  const gWork = on.reduce((a, r) => a + (r.mining_gpus ?? (r.running ? r.gpus || 0 : 0)), 0);
  const gLost = on.reduce((a, r) => a + (r.lost || []).length, 0);
  const gw = $('#fmGpuWork');
  gw.textContent = `${gWork} / ${gAll + gLost} ใบ`;
  gw.className = 'big ' + (gLost ? 't-hot' : gWork < gAll ? 't-warm' : 't-ok');
  $('#fmGpuNote').textContent = [gAll - gWork > 0 && `พัก ${gAll - gWork} ใบ (AI ใช้/เครื่องหยุด)`, gLost && `หลุด ${gLost} ใบ`,
    !(gAll - gWork > 0) && !gLost && 'ขุดครบทุกใบ'].filter(Boolean).join(' · ');
  $('#fmPower').textContent = `ไฟรวม ${Math.round(on.reduce((a, r) => a + (r.power || 0), 0))} W`;
  $('#fmInfo').textContent = f.listening ? `ฟังอยู่ที่พอร์ต ${f.port}` : (f.error || 'ยังไม่ได้เปิดการฟัง');
  $('#farmRows').innerHTML = rows.map(r => {
    const [cls, label] = !r.online ? ['off', 'ออฟไลน์'] : (FARM_STATE[r.state] || ['off', r.state || '—']);
    const url = r.self ? '' : `${ROOT}rig/${r.id}/`;  // เปิดผ่านเครื่องแม่: ใช้ได้ทั้งในบ้านและทาง Tailscale
    const name = esc(r.worker || r.ip || '—');
    const seen = r.self ? 'เครื่องนี้' : r.online ? `${Math.round(r.age)} วิ` : `${fmtDur(r.age)} ที่แล้ว`;
    const child = !r.self && r.platform !== 'windows';
    const chip = !child ? '' : r.pair && r.pair === farmLib.my_pair ? '<span class="chip ok">🔗 จับคู่แล้ว</span>'
      : r.pair ? '<span class="chip bad">⛔ เป็นของเครื่องแม่อื่น</span>'
      : (farmLib.secrets || []).includes(r.id) ? '<span class="chip ok">🔑 ใช้รหัสที่จำไว้</span>' : '<span class="chip">⏳ รอจับคู่</span>';
    // ver ว่าง = แฟลชรุ่นก่อนมีระบบ OTA → อัปเดตผ่านหน้าเว็บไม่ได้ ต้องเขียนแฟลชใหม่ครั้งเดียว
    const noOta = child && farmLib.version && !r.ver;
    const old = child && farmLib.version && r.ver && r.ver !== farmLib.version;
    const verChip = noOta ? '<span class="chip bad" title="แฟลชรุ่นนี้ยังไม่มีระบบอัปเดตจากเครื่องแม่ — เขียนแฟลชรุ่นใหม่ 1 ครั้ง แล้วต่อไปกด ⬆ ได้เลย">📀 เขียนแฟลชใหม่ 1 ครั้ง</span>'
      : old || farmUpd[r.id] ? updChip(r) : '';
    const t = farmTune[r.id];
    const acts = child && r.online ? `<td class="acts parent-only"><button class="btn" data-push="${esc(r.id)}">ส่ง</button><button class="btn auto" data-ai="${esc(r.id)}" ${t?.running ? 'disabled' : ''}>✨ AI</button><button class="btn" data-learn="${esc(r.id)}" title="เก็บค่า OC ที่เครื่องนี้ใช้อยู่เข้าคลังฟาร์ม">เก็บ OC</button><button class="btn" data-rename="${esc(r.id)}" data-name="${esc(r.worker || '')}" title="เปลี่ยนชื่อเครื่องนี้ (ชื่อ worker ที่ pool เห็นด้วย)">✏️ ชื่อ</button>${old ? `<button class="btn auto" data-update="${esc(r.id)}" title="ส่งโปรแกรมรุ่นของเครื่องแม่ไปติดตั้ง">⬆</button>` : ''}<button class="btn" data-diag="${esc(r.id)}" title="ดู log ระบบ: การ์ดหลุด / error ของไดรเวอร์ / เน็ต">🩺</button><button class="btn red" data-reboot="${esc(r.id)}" data-name="${esc(r.worker || '')}" title="รีบูตเครื่องนี้">🔄</button></td>` : '<td class="parent-only"></td>';
    const tuneRow = t && (t.running || t.result) ? `<tr class="tune"><td colspan="11">✨ ${esc(t.phase || '')}${t.running ? ` · ${Math.round((t.progress || 0) * 100)}%` : ''}</td></tr>` : '';
    return `<tr class="${r.online ? '' : 'offline'}">
      <td class="wk">${url ? `<a href="${esc(url)}">${name}</a>` : name}${r.self ? '<span class="me">เครื่องนี้</span>' : ''}${chip}${verChip}${child && r.online ? aiButton(r, 'chip ai-chip') : ''}<span class="pl">${esc(PLAT[r.platform] || r.platform || '')}${r.ip ? ' · ' + esc(r.ip) : ''}</span></td>
      <td class="st"><span class="badge ${cls}">${label}</span>${(r.lost || []).length && r.online ? `<a class="chip bad lostchip" href="${esc(url || '#overview')}"${url ? '' : ' data-goto="overview"'} title="${esc(r.lost.join(' · '))} — กดเพื่อดูแผนผังการ์ดของเครื่องนี้">⚠ การ์ดหลุด ${r.lost.length} · ดูแผนผัง</a>` : ''}</td>
      <td class="r hr" data-l="Hashrate">${r.running && r.online ? fmtHash(r.hashrate) : '—'}</td>
      <td data-l="เหรียญ">${esc([r.coin, r.algo].filter(Boolean).join(' · ') || '—')}</td>
      <td class="r" data-l="GPU">${r.gpus ?? '—'}</td>
      <td class="r ${tclass(r.max_temp)}" data-l="Temp สูงสุด">${r.max_temp == null ? '—' : n0(r.max_temp) + '°'}</td>
      <td class="r" data-l="Power">${n0(r.power)} W</td>
      <td class="r" data-l="Shares">${r.accepted ?? 0} / ${r.rejected ?? 0}</td>
      <td class="r" data-l="ขุดมา">${r.running && r.online ? fmtDur(r.mining_for) : '—'}</td>
      <td class="r muted" data-l="ล่าสุด">${seen}</td>${acts}</tr>${tuneRow}${updRow(r.id)}`;
  }).join('') || '<tr><td colspan="11" class="muted">ยังไม่พบเครื่องอื่น</td></tr>';
  if (farmLib.parent && !RIG_VIEW) farmParentExtras(rows);
  loadEarnings();
}

// ---------- 💰 รายได้ / ค่าไฟ / กำไร ต่อเดือน (ประมาณ) ----------
const baht = v => (v < 0 ? '-' : '') + '฿' + Math.abs(Math.round(v)).toLocaleString('th-TH');
let feLast = 0, feFormInit = false;
async function loadEarnings(force) {
  if (!force && Date.now() - feLast < 30000) return;   // ข้อมูล pool/ราคา ไม่ต้องดึงทุก 5 วินาที
  feLast = Date.now();
  let e; try { e = await api('/api/farm/earnings'); } catch (err) { $('#fmEarn').hidden = true; return; }  // เครื่องแม่รุ่นเก่ายังไม่มี → ซ่อนกล่อง
  $('#fmEarn').hidden = false;
  const t = e.total, sym = Object.keys(e.coins)[0] || '';   // ใช้ชื่อเหรียญตาม flight sheet (PRL) ไม่ใช่ชื่อใน pool (PEARL)
  $('#feHash').textContent = Object.entries(t.hashrate).filter(([, h]) => h > 0).map(([a, h]) => `${fmtHash(h)}`).join(' · ') || '—';
  const gw2 = e.rows.reduce((a, r) => a + (r.mining_gpus || 0), 0), ga2 = e.rows.reduce((a, r) => a + (r.gpus || 0) + (r.lost || 0), 0);
  $('#feRigs').textContent = `${e.rows.filter(r => r.hashrate > 0).length}/${e.rows.length} เครื่องกำลังขุด · การ์ด ${gw2}/${ga2} ใบ · ${Math.round(t.watts)} W`;
  $('#feIncome').textContent = baht(t.income_thb);
  const coinsSum = e.rows.reduce((a, r) => a + r.coins_month, 0);
  $('#feCoins').textContent = coinsSum ? `${coinsSum.toFixed(2)} ${sym}` + (Object.values(e.coins)[0] ? ` · ${sym} $${Object.values(e.coins)[0].price_usd.toFixed(2)}` : '') : '—';
  $('#fePower').textContent = baht(t.power_thb);
  $('#feKwh').textContent = `${Math.round(t.kwh_month).toLocaleString('th-TH')} หน่วย × ฿${e.kwh_thb}`;
  const pf = $('#feProfit'); pf.textContent = baht(t.profit_thb); pf.className = 'big ' + (t.profit_thb >= 0 ? 't-ok' : 't-neg');
  $('#feDay').textContent = `≈ ${baht(t.profit_thb / 30)} / วัน`;
  $('#feInfo').textContent = e.usd_thb ? `1 USD = ${e.usd_thb.toFixed(2)} บาท` : (e.fx_error || '');
  $('#feRows').innerHTML = e.rows.map(r => `<tr><td class="fs-name">${esc(r.worker || '')}</td>
    <td class="r ${r.lost ? 't-hot' : (r.mining_gpus || 0) < (r.gpus || 0) ? 't-warm' : ''}" data-l="การ์ดทำงาน">${r.mining_gpus ?? '—'} / ${(r.gpus || 0) + (r.lost || 0)}${r.lost ? ` <span class="t-hot" title="การ์ดหลุด">⚠${r.lost}</span>` : ''}</td>
    <td class="r" data-l="Hashrate">${r.hashrate ? fmtHash(r.hashrate) : '—'}</td>
    <td class="r" data-l="ไฟ">${Math.round(r.watts)} W</td>
    <td class="r" data-l="เหรียญ/เดือน">${r.coins_month ? r.coins_month.toFixed(2) + ' ' + esc(r.coin) : (r.note ? `<span class="muted">${esc(r.note)}</span>` : '—')}</td>
    <td class="r t-ok" data-l="รายได้">${baht(r.income_thb)}</td>
    <td class="r t-warm" data-l="ค่าไฟ">${baht(r.power_thb)}</td>
    <td class="r ${r.profit_thb >= 0 ? 't-ok' : 't-neg'}" data-l="กำไร">${baht(r.profit_thb)}</td></tr>`).join('');
  if (!feFormInit) { const f = $('#feForm'); f.kwh_thb.value = e.kwh_thb; f.overhead_pct.value = e.overhead_pct; feFormInit = true; }
}
$('#feForm').addEventListener('submit', async ev => {
  ev.preventDefault(); const f = ev.target;
  try { await api('/api/farm/costs', { kwh_thb: +f.kwh_thb.value, overhead_pct: +f.overhead_pct.value }); toast('บันทึกค่าไฟแล้ว'); loadEarnings(true); }
  catch (err) { toast(err.message, true); }
});

// ---------- เครื่องแม่: ส่ง flight sheet / ✨ AI / คลัง OC ----------
async function farmParentExtras(rows) {
  if (!farmFsLoaded) {
    try {
      const fl = await api('/api/flightsheets');
      $('#fmFs').innerHTML = fl.items.map(x => `<option value="${esc(x.id)}"${x.id === fl.active ? ' selected' : ''}>${esc(x.name)}${x.coin ? ' (' + esc(x.coin) + ')' : ''}</option>`).join('');
      farmFsLoaded = true;
    } catch { /* ignore */ }
  }
  try {
    farmLib = await api('/api/farm/library');
    $('#libRows').innerHTML = farmLib.items.map(x => `<tr><td class="fs-name">${esc(x.model)}</td><td data-l="Algo">${esc(x.algo)}</td>
      <td class="r" data-l="Core">${esc(x.CLOCK || '—')}</td><td class="r" data-l="Lock Core">${esc(x.LCLOCK || '—')}</td>
      <td class="r" data-l="Mem">${esc(x.MEM || '—')}</td><td class="r" data-l="Lock Mem">${esc(x.LMEM || '—')}</td>
      <td class="r" data-l="Fan">${esc(x.FAN || '—')}</td><td class="r" data-l="Power">${esc(x.PLIMIT || '—')} W</td>
      <td class="r" data-l="แรง/การ์ด">${x.hashrate ? fmtHash(x.hashrate) : '—'}${x.watts ? ' · ' + Math.round(x.watts) + ' W' : ''}</td>
      <td data-l="จาก">${esc(x.rig || '')}</td></tr>`).join('') || '<tr><td colspan="10" class="muted">ยังว่าง — กด ✨ AI ที่เครื่องลูก หรือ "เก็บ OC" ที่เครื่องที่ตั้งค่าดีแล้ว</td></tr>';
  } catch { /* ignore */ }
  await pollTunes(rows);
}
async function pollTunes(rows) {
  for (const r of rows) {   // สถานะ ✨ AI ของเครื่องที่กำลังตั้งค่า (ดึงผ่านเครื่องแม่)
    const t = farmTune[r.id];
    if (!t?.running) continue;
    try {
      const st = await api(`rig/${r.id}/api/oc/tune`);
      farmTune[r.id] = st;
      if (!st.running && st.result === 'ok') {
        try { const L = await api('/api/farm/learn', { id: r.id }); toast(`✨ ${r.worker}: ตั้งค่าเสร็จ · เก็บค่า ${L.models.join(', ')} เข้าคลังแล้ว`); farmLib = null; }
        catch (e) { toast(e.message, true); }
      }
    } catch { /* ignore */ }
  }
}
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-push],[data-ai],[data-learn],[data-rename],[data-diag],[data-reboot],[data-update]'); if (!b) return;
  b.disabled = true;
  try {
    if (b.dataset.push) {
      const r = await api('/api/farm/push', { fs_id: $('#fmFs').value, rigs: [b.dataset.push], oc: $('#fmWithOc').checked });
      $('#fmMsg').textContent = r.results.map(x => `${x.rig || x.id}: ${x.ok ? '✅' : '❌'} ${x.msg}`).join(' · ');
    } else if (b.dataset.ai) {
      if (!confirm('✨ AI ตั้งค่า OC ให้เครื่องนี้?\n\nตั้งค่าทีละการ์ด → ทดสอบเสถียร 4 นาที → จูนประหยัดไฟ ~10 นาที\nระหว่างนี้แรงขุดจะแกว่ง · ไม่ผ่าน = คืนค่าเดิม')) return;
      const r = await api('/api/farm/ai', { id: b.dataset.ai });
      farmTune[b.dataset.ai] = { running: true, phase: r.from_library ? 'เริ่ม (ใช้ค่าจากคลังฟาร์ม)' : 'เริ่ม (สูตร Auto set)', progress: 0 };
      toast('✨ เริ่มตั้งค่าแล้ว — ดูความคืบหน้าในตาราง');
    } else if (b.dataset.update) {
      await startUpdate(b.dataset.update);
    } else if (b.dataset.reboot) {
      if (!confirm(`🔄 รีบูตเครื่อง ${b.dataset.name}?
หยุดขุด แล้วเปิดใหม่เองใน ~1–2 นาที`)) return;
      await api(`rig/${b.dataset.reboot}/api/system/reboot`, {});
      toast(`สั่งรีบูต ${b.dataset.name} แล้ว — กลับมาในตารางภายใน ~2 นาที`);
    } else if (b.dataset.diag) {
      const d = await api(`rig/${b.dataset.diag}/api/diag`);
      const box = document.createElement('div'); box.className = 'diagbox';
      box.innerHTML = `<div class="panel"><div class="panel-h"><span>🩺 log ระบบ</span><button class="btn" type="button">ปิด</button></div>
        <pre class="log">${esc(['== การ์ดที่ PCIe เห็น ==', d.gpus_pci, '== nvidia-smi ==', d.nvidia_smi, '== kernel (NVIDIA/Xid/PCIe/LAN) ==', d.kernel, '== บริการที่ล้ม ==', d.failed, d.uptime].join('\n'))}</pre></div>`;
      box.querySelector('button').onclick = () => box.remove();
      document.body.appendChild(box);
    } else if (b.dataset.rename) {
      const old = b.dataset.name, raw = prompt(`ชื่อใหม่ของเครื่อง ${old}\n(ภาษาอังกฤษ ตัวเลข - _ เช่น rig02 · ห้ามซ้ำกับเครื่องอื่น)`, old);
      if (!raw || raw.trim() === old) return;
      const name = raw.trim().replace(/\s+/g, '-').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40);
      if (!name) return toast('ชื่อใช้ได้แค่ภาษาอังกฤษ ตัวเลข - และ _', true);
      const dup = [...document.querySelectorAll('[data-rename]')].some(x => x !== b && x.dataset.name.toLowerCase() === name.toLowerCase());
      if (dup && !confirm(`มีเครื่องชื่อ ${name} อยู่แล้ว — pool จะรวมสถิติเป็นเครื่องเดียว · ใช้ชื่อนี้ต่อ?`)) return;
      await api(`rig/${b.dataset.rename}/api/settings/save`, { worker: name });
      const st = await api(`rig/${b.dataset.rename}/api/state`).catch(() => null);
      if (st?.miner?.running) await api(`rig/${b.dataset.rename}/api/miner/restart`, {}).catch(() => null);
      toast(`เปลี่ยนชื่อ ${old} → ${name} แล้ว${st?.miner?.running ? ' · เริ่มขุดใหม่ด้วยชื่อใหม่' : ''}`);
    } else if (b.dataset.learn) {
      const r = await api('/api/farm/learn', { id: b.dataset.learn });
      toast(`เก็บค่า OC ของ ${r.models.join(', ')} เข้าคลังแล้ว`); farmLib = null;
    }
  } catch (err) { toast(err.message, true); }
  finally { b.disabled = false; loadFarm(); }
});
$('#fmPushAll').onclick = async () => {
  const name = $('#fmFs').selectedOptions[0]?.textContent || '';
  if (!confirm(`🚀 ส่ง flight sheet "${name}" ให้ทุกเครื่องลูกที่ออนไลน์?
ทุกเครื่องจะเปลี่ยนไปขุดตามนี้ทันที`)) return;
  try {
    const r = await api('/api/farm/push', { fs_id: $('#fmFs').value, rigs: 'all', oc: $('#fmWithOc').checked });
    $('#fmMsg').textContent = r.results.map(x => `${x.rig || x.id}: ${x.ok ? '✅' : '❌'} ${x.msg}`).join(' · ') || 'ไม่มีเครื่องลูกออนไลน์';
  } catch (err) { toast(err.message, true); }
};
$('#poolBest').onclick = async () => {
  const f = $('#fsForm'), pool = f.pool.value.trim();
  if (!pool) return toast('ใส่ pool ก่อน แล้วกดอีกครั้ง', true);
  const b = $('#poolBest'); b.disabled = true; b.textContent = 'กำลังวัด…';
  try {
    const r = await api('/api/ai/pool?pool=' + encodeURIComponent(pool));
    if (!r.items.length) throw new Error('ติดต่อเซิร์ฟเวอร์ของ pool นี้ไม่ได้เลย');
    const pick = r.items.find(x => x.pick) || r.items[0], same = pick.pool === pool;
    f.pool.value = pick.pool;
    toast('✨ ' + r.items.slice(0, 4).map(x => `${x.pool.split('.')[0]} ${x.ms} ms`).join(' · ')
      + (same ? ' → ตัวที่ใช้อยู่เร็วที่สุดแล้ว' : ` → เปลี่ยนเป็น ${pick.pool} (กดบันทึก)`));
  } catch (err) { toast(err.message, true); }
  b.disabled = false; b.textContent = '✨ เร็วสุด';
};

setInterval(refresh, 3000);
setInterval(loadFarm, 5000);
setInterval(loadFarmLayouts, 10000); setTimeout(loadFarmLayouts, 1200);
setInterval(() => { if (currentTab === 'overview') drawChart(); }, 15000);
setInterval(() => { if (currentTab === 'log') loadLog(); }, 2000);
addEventListener('resize', drawChart);

// ---------- 💰 เหรียญคุ้มค่าไฟ (31/12/2026) ----------
const thb = v => (v < 0 ? '-' : '') + '฿' + Math.abs(v).toLocaleString('th-TH', { maximumFractionDigits: Math.abs(v) < 10 ? 2 : 0 });
let coinBusy = false;
async function loadCoins() {
  if (currentTab !== 'coins' || coinBusy) return;
  let j;
  try { j = await api('/api/coins/best'); }
  catch (e) { $('#coinRows').innerHTML = `<tr><td colspan="9" class="bad">${esc(e.message)}</td></tr>`; return; }
  const gpus = Object.entries(j.gpu_counts || {}).map(([k, n]) => `${n}× ${k.replace('Ti', ' Ti')}`).join(' · ');
  $('#coinInfo').textContent = `${j.rigs} เครื่อง · ${gpus} · ไฟตอนขุด ${Math.round(j.watts)} W${(j.est_power_rigs || []).length ? ` (${j.est_power_rigs.join(', ')} ยังไม่ขุด ใช้ค่าประมาณ)` : ''} · ค่าไฟ ${j.kwh_thb} บาท/หน่วย`;
  const best = j.rows[0];
  $('#coinBanner').innerHTML = best && best.profit_day < 0
    ? `<div class="alert warn coin-alert">ที่ค่าไฟ ${j.kwh_thb} บาท/หน่วย ทุกเหรียญในรายการยัง<b>ขาดทุน</b> — ${esc(best.tag)} ขาดทุนน้อยที่สุด (${thb(best.profit_day)}/วัน) · ถ้าค่าไฟจริงต่ำกว่านี้ แก้ได้ที่แท็บฟาร์ม → สรุปรายได้ฟาร์ม</div>` : '';
  $('#coinRows').innerHTML = j.rows.map((r, i) => {
    const act = r.current ? '<span class="chip ok">⛏️ ขุดอยู่ตอนนี้</span>'
      : !r.wallet ? `<button class="btn small" data-goto="wallets" title="ต้องมีที่อยู่กระเป๋าของ ${esc(r.tag)} ก่อน">+ เพิ่ม wallet ${esc(r.tag)}</button>`
      : `<button class="btn small green" data-coin-apply="${esc(r.tag)}">🚀 ส่งให้ทุกเครื่อง</button>`;
    return `<tr class="${r.current ? 'cur' : ''}">
      <td>${i + 1}</td>
      <td class="coin-name"><b>${esc(r.tag)}</b> <span class="muted">${esc(r.name)}</span><div class="muted small">${esc(r.algorithm)} · ทั้งฟาร์ม ${fmtHash(r.hashrate)} ${r.measured >= 0.9 ? '<span class="hr-tag ok">วัดจริง</span>' : r.measured > 0 ? `<span class="hr-tag ok" title="การ์ดบางรุ่นยังไม่มีค่าวัดจริง (เช่น ไม่ได้ขุดตอนนี้) ใช้ค่ามาตรฐานแทน">วัดจริง ${Math.round(r.measured * 100)}%</span>` : '<span class="hr-tag" title="ยังไม่เคยขุด algo นี้ในฟาร์ม — ใช้แรงขุดมาตรฐานของการ์ดรุ่นนี้ ของจริงอาจต่างได้">ประมาณ</span>'} · 1 ${esc(r.tag)} ≈ ฿${r.price_thb >= 1 ? r.price_thb.toFixed(2) : r.price_thb.toPrecision(2)}</div></td>
      <td class="r" data-l="ได้เหรียญ/วัน">${r.coins_day.toLocaleString('th-TH', { maximumFractionDigits: 3 })}</td>
      <td class="r" data-l="รายได้/วัน">${thb(r.income_day)}</td>
      <td class="r muted" data-l="ค่าไฟ/วัน">${thb(r.power_day)}</td>
      <td class="r ${r.profit_day >= 0 ? 'ok' : 'bad'}" data-l="กำไร/วัน"><b>${thb(r.profit_day)}</b></td>
      <td class="r ${r.profit_day >= 0 ? 'ok' : 'bad'}" data-l="กำไร/เดือน">${thb(r.profit_day * 30)}</td>
      <td data-l="Wallet">${r.wallet ? esc(r.wallet) : '<span class="muted">ยังไม่มี</span>'}</td>
      <td class="acts">${act}</td></tr>`;
  }).join('') || '<tr><td colspan="9" class="muted">ไม่พบเหรียญที่ขุดได้ด้วยการ์ดชุดนี้</td></tr>';

  $('#coinNote').innerHTML = `คำนวณจาก ${esc(j.source)} · 1 BTC = $${Math.round(j.btc_usd).toLocaleString()} · $1 = ${j.usd_thb.toFixed(2)} บาท · ค่าไฟประมาณจากวัตต์ที่ใช้อยู่ตอนนี้ (+${j.overhead_pct}% ไฟส่วนเกิน) เท่ากันทุกเหรียญ`
    + ` · จัดอันดับจาก ${j.candidates} เหรียญที่ SRBMiner + HeroMiners ขุดได้ · อัปเดต ${new Date(j.updated * 1000).toLocaleTimeString('th-TH')}`;
}
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-coin-apply]'); if (!b) return;
  const tag = b.dataset.coinApply;
  if (!confirm(`🚀 เปลี่ยนทุกเครื่องในฟาร์มไปขุด ${tag}?\n\nสร้าง flight sheet ${tag} (HeroMiners สิงคโปร์) → ใช้ที่เครื่องนี้ → ส่งให้ทุกเครื่องลูกที่จับคู่แล้ว\nminer จะรีสตาร์ตทุกเครื่อง · ค่า OC เดิมตั้งไว้สำหรับเหรียญเดิม อาจต้องกด ✨ AI ตั้งใหม่`)) return;
  coinBusy = true; $$('[data-coin-apply]').forEach(x => x.disabled = true);
  $('#coinResult').innerHTML = `<div class="upd coin-prog"><div class="upd-bar"><i style="width:30%"></i></div><span class="upd-text">กำลังส่ง ${esc(tag)} ไปทุกเครื่อง…</span></div>`;
  try {
    const r = await api('/api/coins/apply', { tag });
    $('#coinResult').innerHTML = `<div class="alert info">✅ เปลี่ยนเป็น ${esc(r.coin)} · pool ${esc(r.pool)}<ul class="coin-res">${
      r.results.map(x => `<li class="${x.ok ? 'ok' : 'bad'}">${x.ok ? '✅' : '❌'} ${esc(x.rig || x.id)}: ${esc(x.msg)}</li>`).join('')}</ul></div>`;
    toast(`เปลี่ยนเป็น ${r.coin} แล้ว ${r.results.filter(x => x.ok).length}/${r.results.length} เครื่อง`);
  } catch (err) {
    $('#coinResult').innerHTML = `<div class="alert danger">❌ ${esc(err.message)}</div>`;
  }
  coinBusy = false; loadCoins();
});
setInterval(loadCoins, 60000);
