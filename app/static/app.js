(function () {
'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const today = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
const fmt = d => { if (!d) return ''; const [y, m, dd] = d.split('-').map(Number); return new Date(y, m - 1, dd).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }); };
const dayDiff = (a, b) => Math.round((new Date(b) - new Date(a)) / 864e5);
const RECENT = 'survive-recent-groups';

const match = location.pathname.match(/^\/g\/([A-Za-z0-9_-]+)/);
const code = match ? match[1] : null;
let S = null, tab = null, outs = {};

/* ---------- API ---------- */
async function api(method, path, body) {
  const res = await fetch('/api/groups' + path, {
    method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = 'That did not save. Check your connection and try again.';
    try { const j = await res.json(); if (typeof j.detail === 'string') msg = j.detail; } catch (e) {}
    throw new Error(msg);
  }
  return res.json();
}
function load(state) {
  S = state; outs = {};
  for (const o of S.outs) (outs[o.challenge_id] = outs[o.challenge_id] || {})[o.person_id] = o;
  remember(S.code, S.name);
  render();
}
async function act(method, path, body) {
  try { load(await api(method, '/' + code + path, body)); } catch (e) { alert(e.message); }
}
async function refresh() {
  try { const { version } = await api('GET', '/' + code + '/version'); if (!S || version !== S.version) load(await api('GET', '/' + code)); setNote(); }
  catch (e) { setNote('Can’t reach the scoreboard right now. What you see may be out of date.'); }
}
function setNote(msg) { $('#syncNote').textContent = msg || (S ? 'Anyone with this page’s link can see and change the scores, so only share it with your group.' : ''); }

function remember(c, name) {
  let r = []; try { r = JSON.parse(localStorage.getItem(RECENT)) || []; } catch (e) {}
  r = [{ code: c, name }, ...r.filter(x => x.code !== c)].slice(0, 10);
  localStorage.setItem(RECENT, JSON.stringify(r));
}

/* ---------- landing ---------- */
function landing() {
  $('#groupLabel').textContent = '';
  $('#tabs').innerHTML = '';
  let recent = []; try { recent = JSON.parse(localStorage.getItem(RECENT)) || []; } catch (e) {}
  let h = `<div class="card"><h3>Start a group</h3><div class="sub">You get a link to share. Anyone with the link can keep score.</div>
    <form id="newGroup"><label>Group name</label><input name="name" required maxlength="80" placeholder="The Boone family">
    <label style="display:flex;gap:8px;align-items:center;color:var(--ink)"><input type="checkbox" name="xmas" checked style="width:auto"> Start with the four Christmas song challenges</label>
    <div class="actions" style="justify-content:flex-start"><button class="btn primary">Create group</button></div></form></div>`;
  if (recent.length) {
    h += '<div class="card"><h3>Your groups</h3>';
    for (const g of recent) h += `<div class="row"><div class="name">${esc(g.name)}</div><a class="btn small" href="/g/${encodeURIComponent(g.code)}">Open</a></div>`;
    h += '</div>';
  }
  $('#view').innerHTML = h;
  $('#newGroup').addEventListener('submit', async e => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try { const s = await api('POST', '', { name: fd.get('name').trim(), template: fd.get('xmas') ? 'xmas' : null }); remember(s.code, s.name); location.href = '/g/' + s.code; }
    catch (err) { alert(err.message); }
  });
}

/* ---------- group views ---------- */
function seasons() { const s = [...new Set(S.challenges.map(c => c.season))].sort().reverse(); return s.length ? s : [String(new Date().getFullYear())]; }
function status(c) { const t = today(); if (t < c.start) return 'upcoming'; if (t > c.end) return 'over'; return 'live'; }
const outOf = (c, p) => (outs[c.id] || {})[p.id];
const survivors = c => S.people.filter(p => !outOf(c, p));

function render() {
  $('#groupLabel').textContent = S.name;
  const ss = seasons();
  if (!tab || (tab !== 'all' && tab !== 'setup' && !ss.includes(tab))) tab = ss[0];
  const tabs = [...ss.map(s => [s, s + ' season']), ['all', 'All-time'], ['setup', 'Setup']];
  $('#tabs').innerHTML = tabs.map(([k, l]) => `<button class="tab" role="tab" data-tab="${esc(k)}" aria-selected="${tab === k}">${esc(l)}</button>`).join('');
  if (document.activeElement && document.activeElement.id === 'gname') return;
  $('#view').innerHTML = tab === 'all' ? allTime() : tab === 'setup' ? setup() : season(tab);
}

function season(s) {
  const list = S.challenges.filter(c => c.season === s).sort((a, b) => a.start.localeCompare(b.start) || a.name.localeCompare(b.name));
  let h = '';
  if (!list.length) h += '<div class="card empty">No challenges this season yet.</div>';
  for (const c of list) {
    const st = status(c), len = dayDiff(c.start, c.end) + 1;
    const done = st === 'over' ? len : st === 'upcoming' ? 0 : Math.min(len, dayDiff(c.start, today()) + 1);
    const lbl = st === 'live' ? `Day ${done} of ${len}` : st === 'over' ? 'Finished' : `Starts ${fmt(c.start)}`;
    h += `<div class="card"><div class="meta"><div><h3>${esc(c.name)}</h3><div class="sub">${c.thing ? esc(c.thing) + ' · ' : ''}${fmt(c.start)} to ${fmt(c.end)}</div></div>
      <div class="sub" style="text-align:right">${lbl}<br>${S.people.length ? survivors(c).length + ' still in' : ''}</div></div>
      <div class="bar"><i style="width:${len ? done / len * 100 : 0}%"></i></div>`;
    if (!S.people.length) h += '<div class="empty">Add people in Setup to start keeping score.</div>';
    const ppl = [...S.people].sort((a, b) => { const oa = outOf(c, a), ob = outOf(c, b); if (!oa && ob) return -1; if (oa && !ob) return 1; if (oa && ob) return ob.date.localeCompare(oa.date); return a.name.localeCompare(b.name); });
    for (const p of ppl) {
      const o = outOf(c, p); let pill, btn = '';
      if (o) { pill = `<span class="pill out">Out ${fmt(o.date)}</span>`; btn = `<button class="btn small" data-act="undo" data-c="${c.id}" data-p="${p.id}">Undo</button>`; }
      else { pill = st === 'over' ? '<span class="pill win">Survived 🏆</span>' : '<span class="pill in">Still in</span>'; if (st !== 'upcoming') btn = `<button class="btn small danger" data-act="out" data-c="${c.id}" data-p="${p.id}">Got me</button>`; }
      h += `<div class="row"><div class="name"><strong>${esc(p.name)}</strong>${o && o.note ? `<div class="note">${esc(o.note)}</div>` : ''}</div>${pill}${btn}</div>`;
    }
    h += '</div>';
  }
  h += `<button class="btn" data-act="newChallenge" data-season="${esc(s)}">+ Add a challenge to ${esc(s)}</button>`;
  return h;
}

function allTime() {
  if (!S.people.length) return '<div class="card empty">Add people in Setup first.</div>';
  const over = S.challenges.filter(c => status(c) === 'over');
  const rows = S.people.map(p => {
    let wins = 0, days = 0;
    for (const c of over) { const o = outOf(c, p); if (!o) wins++; days += o ? Math.max(0, dayDiff(c.start, o.date)) : dayDiff(c.start, c.end) + 1; }
    return { p, wins, played: over.length, days };
  }).sort((a, b) => b.wins - a.wins || b.days - a.days);
  let h = `<div class="card"><h3>Leaderboard</h3><div class="sub">Counts finished challenges only. Ties go to whoever lasted more total days.</div>
  <table><thead><tr><th>Name</th><th class="n">Survived</th><th class="n">Played</th><th class="n">Days lasted</th></tr></thead><tbody>`;
  rows.forEach((r, i) => { h += `<tr><td>${i === 0 && r.wins ? '👑 ' : ''}${esc(r.p.name)}</td><td class="n">${r.wins}</td><td class="n">${r.played}</td><td class="n">${r.days}</td></tr>`; });
  h += '</tbody></table></div>';
  for (const n of [...new Set(S.challenges.map(c => c.name))]) {
    h += `<div class="card"><h3>${esc(n)}</h3>`;
    for (const c of S.challenges.filter(c => c.name === n).sort((a, b) => b.season.localeCompare(a.season))) {
      const st = status(c), sv = survivors(c).map(p => p.name);
      h += `<div class="row"><div class="name">${esc(c.season)}</div><div class="sub" style="text-align:right">${st === 'over' ? (sv.length ? 'Survived: ' + esc(sv.join(', ')) : 'Nobody made it') : st === 'live' ? 'In progress' : 'Not started'}</div></div>`;
    }
    h += '</div>';
  }
  return h;
}

function setup() {
  let h = `<div class="card"><h3>Group</h3><label for="gname">Group name</label><input id="gname" maxlength="80" value="${esc(S.name)}">
    <label>Share link</label><div style="display:flex;gap:8px"><input readonly id="shareLink" value="${esc(location.origin + '/g/' + S.code)}"><button class="btn" data-act="copyLink">Copy</button></div></div>`;
  h += `<div class="card"><div class="meta"><h3>People</h3><button class="btn small primary" data-act="addPerson">+ Add person</button></div>`;
  if (!S.people.length) h += '<div class="empty">Nobody yet.</div>';
  for (const p of S.people) h += `<div class="row"><div class="name">${esc(p.name)}</div><button class="btn small" data-act="renamePerson" data-p="${p.id}">Rename</button><button class="btn small danger" data-act="delPerson" data-p="${p.id}">Remove</button></div>`;
  h += `</div><div class="card"><div class="meta"><h3>Challenges</h3><button class="btn small primary" data-act="newChallenge">+ New</button></div>`;
  for (const c of [...S.challenges].sort((a, b) => b.season.localeCompare(a.season) || a.name.localeCompare(b.name)))
    h += `<div class="row"><div class="name"><strong>${esc(c.name)}</strong><div class="note">${esc(c.season)} · ${fmt(c.start)} to ${fmt(c.end)}</div></div><button class="btn small" data-act="editChallenge" data-c="${c.id}">Edit</button></div>`;
  if (S.challenges.length) h += `<div style="margin-top:10px"><button class="btn" data-act="newSeason">Copy the latest season to a new season</button></div>`;
  return h + '</div>';
}

/* ---------- dialogs ---------- */
const dlg = $('#dlg'), form = $('#dlgForm');
function ask(html, onOk, okLabel = 'Save') {
  form.innerHTML = html + `<div class="actions"><button class="btn" value="cancel" formnovalidate>Cancel</button><button class="btn primary" value="ok">${okLabel}</button></div>`;
  dlg.onclose = () => { if (dlg.returnValue === 'ok') onOk(new FormData(form)); };
  dlg.returnValue = ''; dlg.showModal();
  const f = form.querySelector('input:not([type=checkbox]),textarea'); if (f) f.focus();
}
function challengeForm(c, season) {
  const y = season || String(new Date().getFullYear());
  c = c || { name: '', thing: '', start: y + '-12-01', end: y + '-12-24', season: y };
  return `<h3 style="margin-top:0">${c.id ? 'Edit challenge' : 'New challenge'}</h3>
  <label>Name</label><input name="name" required maxlength="100" value="${esc(c.name)}" placeholder="e.g. Whamageddon">
  <label>What you're avoiding</label><input name="thing" maxlength="200" value="${esc(c.thing)}" placeholder="A song, a word, a food, anything">
  <div class="grid2"><div><label>Starts</label><input type="date" name="start" required value="${esc(c.start)}"></div><div><label>Ends</label><input type="date" name="end" required value="${esc(c.end)}"></div></div>
  <label>Season</label><input name="season" required maxlength="40" value="${esc(c.season)}" placeholder="2026">
  ${c.id ? `<label style="display:flex;gap:8px;align-items:center;color:var(--out)"><input type="checkbox" name="del" style="width:auto"> Delete this challenge</label>` : ''}`;
}
const chFrom = fd => ({ name: fd.get('name').trim(), thing: fd.get('thing').trim(), start: fd.get('start'), end: fd.get('end'), season: fd.get('season').trim() });

document.addEventListener('click', e => {
  const t = e.target.closest('[data-tab]');
  if (t) { tab = t.dataset.tab; render(); return; }
  const b = e.target.closest('[data-act]'); if (!b || !S) return;
  const a = b.dataset.act, c = S.challenges.find(x => x.id === b.dataset.c), p = S.people.find(x => x.id === b.dataset.p);
  if (a === 'out') ask(`<h3 style="margin-top:0">${esc(p.name)} is out</h3><div class="sub">${esc(c.name)}</div>
    <label>When</label><input type="date" name="date" value="${today() < c.end ? today() : esc(c.end)}" min="${esc(c.start)}" max="${esc(c.end)}" required>
    <label>Where (optional)</label><input name="note" maxlength="200" placeholder="Grocery store, car radio…">`,
    fd => act('PUT', `/challenges/${c.id}/outs/${p.id}`, { date: fd.get('date'), note: fd.get('note').trim() }), 'Mark out');
  if (a === 'undo') act('DELETE', `/challenges/${c.id}/outs/${p.id}`);
  if (a === 'addPerson') ask('<h3 style="margin-top:0">Add person</h3><label>Name</label><input name="name" required maxlength="60">', fd => act('POST', '/people', { name: fd.get('name').trim() }), 'Add');
  if (a === 'renamePerson') ask(`<h3 style="margin-top:0">Rename</h3><label>Name</label><input name="name" required maxlength="60" value="${esc(p.name)}">`, fd => act('PATCH', `/people/${p.id}`, { name: fd.get('name').trim() }));
  if (a === 'delPerson' && confirm(`Remove ${p.name} and all their scores?`)) act('DELETE', `/people/${p.id}`);
  if (a === 'newChallenge') ask(challengeForm(null, b.dataset.season), fd => act('POST', '/challenges', chFrom(fd)), 'Add');
  if (a === 'editChallenge') ask(challengeForm(c), fd => {
    if (fd.get('del')) { if (confirm(`Delete ${c.name} and its scores?`)) act('DELETE', `/challenges/${c.id}`); return; }
    act('PUT', `/challenges/${c.id}`, chFrom(fd));
  });
  if (a === 'newSeason') {
    const src = seasons()[0], ny = /^\d+$/.test(src) ? String(Number(src) + 1) : '';
    ask(`<h3 style="margin-top:0">New season</h3><div class="sub">Copies the ${esc(src)} challenges with the dates moved forward a year.</div><label>Season name</label><input name="season" required maxlength="40" value="${esc(ny)}">`,
      fd => { tab = fd.get('season').trim(); act('POST', `/seasons/${encodeURIComponent(src)}/copy`, { name: tab }); }, 'Create');
  }
  if (a === 'copyLink') { const i = $('#shareLink'); i.select(); (navigator.clipboard ? navigator.clipboard.writeText(i.value) : Promise.reject()).then(() => { b.textContent = 'Copied'; }, () => document.execCommand('copy')); }
});
document.addEventListener('change', e => { if (e.target.id === 'gname') { const g = e.target.value.trim(); if (g && g !== S.name) act('PATCH', '', { name: g }); } });

/* ---------- start ---------- */
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
if (!code) landing();
else {
  api('GET', '/' + code).then(load, () => { $('#view').innerHTML = '<div class="card empty">That group link didn’t work. Check it with whoever sent it.</div>'; });
  setInterval(() => { if (document.visibilityState === 'visible') refresh(); }, 15000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') refresh(); });
}
})();
