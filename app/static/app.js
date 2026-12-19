(function () {
'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const today = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
const fmt = d => { if (!d) return ''; const [y, m, dd] = d.split('-').map(Number); return new Date(y, m - 1, dd).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }); };
const dayDiff = (a, b) => Math.round((new Date(b) - new Date(a)) / 864e5);

const path = location.pathname;
const groupMatch = path.match(/^\/g\/([A-Za-z0-9_-]+)/);
const joinMatch = path.match(/^\/join\/([A-Za-z0-9_-]+)/);
let ME = null, S = null, tab = null, outs = {};

/* ---------- API ---------- */
class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }
async function api(method, url, body) {
  const res = await fetch('/api' + url, {
    method, credentials: 'same-origin',
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = 'That did not save. Check your connection and try again.';
    try { const j = await res.json(); if (typeof j.detail === 'string') msg = j.detail; else if (Array.isArray(j.detail)) msg = 'Please check what you entered.'; } catch (e) {}
    throw new ApiError(res.status, msg);
  }
  return res.json();
}
const go = url => { location.href = url; };

/* ---------- header ---------- */
function header(label) {
  $('#groupLabel').textContent = label || '';
  $('#account').innerHTML = ME ? `<a href="/" class="btn small">My groups</a> <button class="btn small" data-act="account">${esc(ME.name)}</button>` : '';
}

/* ---------- sign in / sign up / reset ---------- */
function checkEmailView(email, next, kind) {
  header(''); $('#tabs').innerHTML = '';
  const what = kind === 'reset' ? 'a link to choose a new password' : 'a link to confirm your email';
  $('#view').innerHTML = `<div class="card"><h3>Check your email</h3>
    <div class="sub">If <strong>${esc(email)}</strong> can be used here, we’ve sent ${what}. It can take a minute, and it may land in spam.</div>
    <p class="note" id="resendMsg"></p>
    <div class="actions" style="justify-content:space-between">
      <button class="btn" id="backBtn">Back to sign in</button>
      ${kind === 'reset' ? '' : '<button class="btn" id="resendBtn">Send it again</button>'}
    </div></div>`;
  $('#backBtn').onclick = () => authView(next, null, 'login');
  if ($('#resendBtn')) $('#resendBtn').onclick = async () => {
    try { await api('POST', '/auth/resend', { email, next: nextPath(next) }); $('#resendMsg').textContent = 'Sent again.'; }
    catch (e) { $('#resendMsg').textContent = e.message; }
  };
}
// The path to come back to after confirming, if it's a join link or a group.
const nextPath = () => (/^\/(join|g)\/[A-Za-z0-9_-]+$/.test(location.pathname) ? location.pathname : null);

function authView(next, intro, startMode) {
  header('');
  $('#tabs').innerHTML = '';
  let mode = startMode || 'signup';
  const titles = { signup: 'Create an account', login: 'Sign in', forgot: 'Reset your password' };
  const draw = () => {
    $('#view').innerHTML = `${intro ? `<div class="card"><div class="sub">${intro}</div></div>` : ''}
    <div class="card"><h3>${titles[mode]}</h3>
      <form id="authForm">
        ${mode === 'signup' ? '<label>Your name</label><input name="name" required maxlength="60" autocomplete="name">' : ''}
        <label>Email</label><input name="email" type="email" required autocomplete="email">
        ${mode !== 'forgot' ? `<label>Password</label><input name="password" type="password" required minlength="${mode === 'signup' ? 8 : 1}" autocomplete="${mode === 'signup' ? 'new-password' : 'current-password'}">` : '<div class="note">We’ll email you a link to choose a new password.</div>'}
        ${mode === 'signup' ? '<div class="note">At least 8 characters. We’ll email you a link to confirm your address.</div>' : ''}
        <p class="note" id="authErr" style="color:var(--out)"></p>
        <div class="actions" style="justify-content:space-between;flex-wrap:wrap">
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${mode !== 'signup' ? '<button type="button" class="btn" data-mode="signup">Create an account</button>' : '<button type="button" class="btn" data-mode="login">I have an account</button>'}
            ${mode === 'login' ? '<button type="button" class="btn" data-mode="forgot">Forgot password?</button>' : ''}
            ${mode === 'forgot' ? '<button type="button" class="btn" data-mode="login">Sign in</button>' : ''}
          </div>
          <button class="btn primary">${mode === 'signup' ? 'Create account' : mode === 'login' ? 'Sign in' : 'Send link'}</button>
        </div>
      </form></div>`;
    $('#view').querySelectorAll('[data-mode]').forEach(b => { b.onclick = () => { mode = b.dataset.mode; draw(); }; });
    $('#authForm').onsubmit = async e => {
      e.preventDefault();
      const fd = Object.fromEntries(new FormData(e.target));
      try {
        if (mode === 'signup') { await api('POST', '/auth/signup', { ...fd, next: nextPath() }); return checkEmailView(fd.email, next, 'verify'); }
        if (mode === 'forgot') { await api('POST', '/auth/forgot', { email: fd.email }); return checkEmailView(fd.email, next, 'reset'); }
        ME = await api('POST', '/auth/login', fd); await next();
      } catch (err) {
        if (err.status === 403 && err.message === 'unconfirmed') {
          $('#authErr').innerHTML = 'You haven’t confirmed your email yet. <button type="button" class="btn small" id="resendNow">Send the link again</button>';
          $('#resendNow').onclick = async () => { await api('POST', '/auth/resend', { email: fd.email, next: nextPath() }).catch(() => {}); checkEmailView(fd.email, next, 'verify'); };
        } else $('#authErr').textContent = err.message;
      }
    };
  };
  draw();
}

async function verifyView(token) {
  header(''); $('#tabs').innerHTML = '';
  $('#view').innerHTML = '<div class="card empty">Confirming your email…</div>';
  try {
    const r = await api('POST', '/auth/verify', { token });
    history.replaceState(null, '', '/');
    go(r.next || '/');
  } catch (e) {
    $('#view').innerHTML = `<div class="card"><h3>That link didn’t work</h3><div class="sub">${esc(e.message)}</div>
      <div class="actions" style="justify-content:flex-start"><a class="btn" href="/">Sign in</a></div></div>`;
  }
}

function resetView(token) {
  header(''); $('#tabs').innerHTML = '';
  $('#view').innerHTML = `<div class="card"><h3>Choose a new password</h3>
    <form id="resetForm"><label>New password</label><input name="password" type="password" required minlength="8" autocomplete="new-password">
    <div class="note">At least 8 characters. This signs you out everywhere else.</div>
    <p class="note" id="resetErr" style="color:var(--out)"></p>
    <div class="actions"><button class="btn primary">Save password</button></div></form></div>`;
  $('#resetForm').onsubmit = async e => {
    e.preventDefault();
    try { await api('POST', '/auth/reset', { token, password: new FormData(e.target).get('password') }); history.replaceState(null, '', '/'); go('/'); }
    catch (err) { $('#resetErr').textContent = err.message; }
  };
}

/* ---------- shared bits ---------- */
function status(c) { const t = today(); if (t < c.start) return 'upcoming'; if (t > c.end) return 'over'; return 'live'; }
function progress(c) {
  const st = status(c), len = dayDiff(c.start, c.end) + 1;
  const done = st === 'over' ? len : st === 'upcoming' ? 0 : Math.min(len, dayDiff(c.start, today()) + 1);
  return { st, len, done, label: st === 'live' ? `Day ${done} of ${len}` : st === 'over' ? 'Finished' : `Starts ${fmt(c.start)}` };
}
function outPill(o, st) {
  if (o) return `<span class="pill out">Out ${fmt(o.date)}</span>`;
  return st === 'over' ? '<span class="pill win">Survived 🏆</span>' : '<span class="pill in">Still in</span>';
}
const resultUrl = (cid, year, subject) => `/challenges/${encodeURIComponent(cid)}/${year}/results/${encodeURIComponent(subject)}`;
let ANCHORS = null;
async function anchors() { if (!ANCHORS) ANCHORS = (await api('GET', '/dates')).anchors; return ANCHORS; }

/* ---------- home: my challenges and groups ---------- */
function myChallenges() {
  const playing = ME.challenges.filter(c => c.playing), notPlaying = ME.challenges.filter(c => !c.playing);
  let h = `<div class="card"><div class="meta"><h3>Your challenges</h3><button class="btn small primary" data-act="newChallenge">+ New</button></div>`;
  if (!playing.length) h += '<div class="empty">You’re not playing anything right now.</div>';
  for (const c of playing) {
    const cur = c.current, { st, label } = progress(cur);
    let btn = '';
    if (cur.out) btn = `<button class="btn small" data-act="myUndo" data-c="${esc(c.id)}">Undo</button>`;
    else if (st === 'live') btn = `<button class="btn small danger" data-act="myOut" data-c="${esc(c.id)}">I heard it</button>`;
    h += `<div class="row"><div class="name"><strong>${esc(c.name)}</strong>
      <div class="note">${c.thing ? esc(c.thing) + ' · ' : ''}${label}${c.recurring ? ' · every year' : ''}</div>
      ${cur.out && cur.out.note ? `<div class="note">${esc(cur.out.note)}</div>` : ''}
      <div class="note"><button class="linkbtn" data-act="chMenu" data-c="${esc(c.id)}">Options</button></div></div>${outPill(cur.out, st)}${btn}</div>`;
  }
  for (const c of notPlaying) h += `<div class="row"><div class="name"><strong>${esc(c.name)}</strong><div class="note">You made this but aren’t playing it.</div></div><button class="btn small" data-act="rejoin" data-c="${esc(c.id)}">Play</button></div>`;
  h += '</div>';
  // Quiet link to rejoin built-in challenges someone left.
  if (ME.builtins_left.length) h += `<p class="note" style="margin:-4px 2px 12px"><button class="linkbtn" data-act="addBack">Add back ${ME.builtins_left.length === 1 ? esc(ME.builtins_left[0].name) : ME.builtins_left.length + ' Christmas challenges'}</button></p>`;
  return h;
}
function home() {
  S = null; header(''); $('#tabs').innerHTML = '';
  let h = pushCard() + myChallenges() + '<div class="card"><div class="meta"><h3>Your groups</h3><button class="btn small primary" data-act="newGroup">+ New group</button></div>';
  if (!ME.groups.length) h += '<div class="empty">Play along with family or friends. Start a group, or open a join link someone sent you.</div>';
  for (const g of ME.groups) h += `<div class="row"><div class="name"><strong>${esc(g.name)}</strong><div class="note">${g.role === 'owner' ? 'Owner' : 'Member'}</div></div><a class="btn small" href="/g/${encodeURIComponent(g.id)}">Open</a></div>`;
  $('#view').innerHTML = h + '</div>';
}
async function reloadMe() { ME = await api('GET', '/me'); if (!S) home(); }

function newGroupDialog() {
  const mine = ME.challenges.filter(c => c.playing);
  ask(`<h3 style="margin-top:0">Start a group</h3><label>Group name</label><input name="name" required maxlength="80" placeholder="The Boone family">
    <label>Challenges on the group’s board</label><div class="note">Members can join any of them. You can add more later.</div>
    ${mine.map(c => `<label style="display:flex;gap:10px;align-items:center;color:var(--ink);margin:10px 0"><input type="checkbox" name="c" value="${esc(c.id)}" checked style="width:auto"> ${esc(c.name)}</label>`).join('') || '<div class="empty">You can add challenges after the group is made.</div>'}`,
    async fd => {
      try { const s = await api('POST', '/groups', { name: fd.get('name').trim(), challenge_ids: fd.getAll('c') }); go('/g/' + s.id); }
      catch (e) { alert(e.message); }
    }, 'Create group');
}
function addBackDialog() {
  ask(`<h3 style="margin-top:0">Add back</h3><div class="sub">These restart every year from Black Friday through Dec 24.</div>
    ${ME.builtins_left.map(c => `<label style="display:flex;gap:10px;align-items:center;color:var(--ink);margin:12px 0"><input type="checkbox" name="c" value="${esc(c.id)}" checked style="width:auto"> ${esc(c.name)}</label>`).join('')}`,
    async fd => { try { for (const id of fd.getAll('c')) await api('PUT', `/challenges/${id}/play`, { playing: true }); await reloadMe(); } catch (e) { alert(e.message); } },
    'Add back');
}
function challengeMenu(c) {
  ask(`<h3 style="margin-top:0">${esc(c.name)}</h3><div class="sub">${esc(c.rule)}</div>
    <div class="actions" style="justify-content:flex-start;flex-wrap:wrap">
      ${c.mine ? '<button type="button" class="btn" id="mEdit">Edit</button>' : ''}
      <button type="button" class="btn danger" id="mLeave">Stop playing</button>
      ${c.mine ? '<button type="button" class="btn danger" id="mDelete">Delete for everyone</button>' : ''}
    </div><div class="note">Stopping takes you off every board that has this challenge. Your past results stay.</div>`, () => {}, 'Done');
  if ($('#mEdit')) $('#mEdit').onclick = () => { dlg.close(); challengeDialog(c); };
  $('#mLeave').onclick = async () => { if (!confirm(`Stop playing ${c.name}?`)) return; dlg.close(); await api('PUT', `/challenges/${c.id}/play`, { playing: false }).catch(e => alert(e.message)); afterChange(); };
  if ($('#mDelete')) $('#mDelete').onclick = async () => { if (!confirm(`Delete ${c.name} and every result in it, for everyone? This can’t be undone.`)) return; dlg.close(); await api('DELETE', `/challenges/${c.id}`).catch(e => alert(e.message)); afterChange(); };
}
async function afterChange() { await reloadMe(); if (S) load(await api('GET', `/groups/${S.id}`)); }

/* ---------- challenge form, with floating dates ---------- */
function ruleFields(prefix, rule, list) {
  const isDate = !rule || rule.anchor.startsWith('date:');
  const md = isDate && rule ? rule.anchor.slice(5) : '12-24';
  const off = rule ? rule.offset : 0;
  return `<div class="grid2">
    <div><select name="${prefix}_anchor"><option value="date" ${isDate ? 'selected' : ''}>A date…</option>
      ${list.map(a => `<option value="${a.key}" ${rule && rule.anchor === a.key ? 'selected' : ''}>${esc(a.label)}</option>`).join('')}</select></div>
    <div><input type="text" name="${prefix}_md" value="${esc(md)}" placeholder="MM-DD" pattern="\\d{2}-\\d{2}" ${isDate ? '' : 'hidden'}></div></div>
    <div style="display:flex;gap:8px;align-items:center;margin-top:6px"><input type="number" name="${prefix}_offset" value="${off}" min="-180" max="180" style="width:90px"><span class="note">days after (use a minus sign for days before)</span></div>`;
}
function readRule(fd, prefix) {
  const a = fd.get(prefix + '_anchor');
  return { anchor: a === 'date' ? 'date:' + fd.get(prefix + '_md') : a, offset: Number(fd.get(prefix + '_offset') || 0) };
}
async function challengeDialog(c, groupId) {
  let list;
  try { list = await anchors(); } catch (e) { alert(e.message); return; }
  const recurring = c ? c.recurring : true;
  const startRule = c && c.recurring ? { anchor: c.start_anchor, offset: c.start_offset } : { anchor: 'black_friday', offset: 0 };
  const endRule = c && c.recurring ? { anchor: c.end_anchor, offset: c.end_offset } : { anchor: 'date:12-24', offset: 0 };
  const y = new Date().getFullYear();
  ask(`<h3 style="margin-top:0">${c ? 'Edit challenge' : 'New challenge'}</h3>
    <label>Name</label><input name="name" required maxlength="100" value="${esc(c ? c.name : '')}" placeholder="e.g. Whamageddon">
    <label>What you're avoiding</label><input name="thing" maxlength="200" value="${esc(c ? c.thing : '')}" placeholder="A song, a word, a food, anything">
    <label>How often</label>
    <div style="display:flex;gap:16px"><label style="display:flex;gap:6px;align-items:center;color:var(--ink);margin:0"><input type="radio" name="recurring" value="1" ${recurring ? 'checked' : ''} style="width:auto"> Every year</label>
    <label style="display:flex;gap:6px;align-items:center;color:var(--ink);margin:0"><input type="radio" name="recurring" value="0" ${recurring ? '' : 'checked'} style="width:auto"> One time</label></div>
    <div id="yearlyFields" ${recurring ? '' : 'hidden'}>
      <label>Starts (12:01am)</label>${ruleFields('s', startRule, list)}
      <label>Ends (11:59pm)</label>${ruleFields('e', endRule, list)}
      <div class="note" id="preview" style="margin-top:8px"></div>
    </div>
    <div id="onceFields" class="grid2" ${recurring ? 'hidden' : ''}>
      <div><label>Starts</label><input type="date" name="start_date" value="${esc(c && c.start_date || y + '-12-01')}"></div>
      <div><label>Ends</label><input type="date" name="end_date" value="${esc(c && c.end_date || y + '-12-24')}"></div>
    </div>
    <p class="note" id="chErr" style="color:var(--out)"></p>`,
    async fd => {
      const rec = fd.get('recurring') === '1';
      const body = { name: fd.get('name').trim(), thing: fd.get('thing').trim(), recurring: rec };
      if (rec) { body.start = readRule(fd, 's'); body.end = readRule(fd, 'e'); }
      else { body.start_date = fd.get('start_date'); body.end_date = fd.get('end_date'); }
      if (groupId) body.group_id = groupId;
      try { await api(c ? 'PUT' : 'POST', c ? `/challenges/${c.id}` : '/challenges', body); await afterChange(); }
      catch (e) { alert(e.message); }
    }, c ? 'Save' : 'Create');
  const f = form;
  const sync = async () => {
    const fd = new FormData(f), rec = fd.get('recurring') === '1';
    $('#yearlyFields').hidden = !rec; $('#onceFields').hidden = rec;
    for (const p of ['s', 'e']) f.querySelector(`[name=${p}_md]`).hidden = fd.get(p + '_anchor') !== 'date';
    if (!rec) return;
    try {
      const r = await api('POST', '/dates/preview', { start: readRule(fd, 's'), end: readRule(fd, 'e') });
      $('#preview').innerHTML = 'Coming dates: ' + r.seasons.map(x => `${x.year}: ${fmt(x.start)} to ${fmt(x.end)}`).join(' · ');
    } catch (e) { $('#preview').textContent = 'Check the dates. ' + (e.message || ''); }
  };
  f.oninput = sync; f.onchange = sync; sync();
}

/* ---------- join ---------- */
async function joinView(code) {
  let info;
  try { info = await api('GET', '/invites/' + code); }
  catch (e) { header(''); $('#view').innerHTML = `<div class="card empty">${esc(e.message)}</div>`; return; }
  const doJoin = async () => { const s = await api('POST', `/invites/${code}/join`, {}); go('/g/' + s.id); };
  if (!ME) return authView(doJoin, `You’ve been invited to join <strong>${esc(info.name)}</strong>. Create an account or sign in to join.`);
  header('');
  $('#view').innerHTML = `<div class="card"><h3>Join ${esc(info.name)}?</h3><div class="sub">You’ll be added as a player in this group’s challenges.</div>
    <div class="actions" style="justify-content:flex-start"><button class="btn primary" id="joinBtn">Join group</button></div></div>`;
  $('#joinBtn').onclick = () => doJoin().catch(e => alert(e.message));
}

/* ---------- group ---------- */
function load(state) {
  S = state;
  S.byId = Object.fromEntries(S.challenges.map(c => [c.id, c]));
  render();
}
async function act(method, url, body) {
  try { load(await api(method, `/groups/${S.id}` + url, body)); } catch (e) { alert(e.message); }
}
async function call(method, url, body) {
  try { await api(method, url, body); load(await api('GET', `/groups/${S.id}`)); } catch (e) { alert(e.message); }
}
async function refresh() {
  try { const { version } = await api('GET', `/groups/${S.id}/version`); if (version !== S.version) load(await api('GET', `/groups/${S.id}`)); setNote(''); }
  catch (e) { setNote(e.status === 404 ? 'You’re no longer in this group.' : 'Can’t reach the scoreboard right now. What you see may be out of date.'); }
}
function setNote(msg) { $('#syncNote').textContent = msg; }

const isOwner = () => S.role === 'owner';
function seasons() { const s = [...new Set(S.instances.map(c => c.season))].sort().reverse(); return s.length ? s : [String(new Date().getFullYear())]; }
const survivors = c => c.players.filter(p => !p.out);

function render() {
  header(S.name);
  const ss = seasons();
  if (!tab || (tab !== 'all' && tab !== 'setup' && !ss.includes(tab))) tab = ss[0];
  const tabs = [...ss.map(s => [s, s + ' season']), ['all', 'All-time'], ['setup', 'Group']];
  $('#tabs').innerHTML = tabs.map(([k, l]) => `<button class="tab" role="tab" data-tab="${esc(k)}" aria-selected="${tab === k}">${esc(l)}</button>`).join('');
  if (document.activeElement && document.activeElement.id === 'gname') return;
  $('#view').innerHTML = tab === 'all' ? allTime() : tab === 'setup' ? setup() : season(tab);
}

function season(s) {
  const list = S.instances.filter(c => c.season === s).sort((a, b) => a.start.localeCompare(b.start) || a.name.localeCompare(b.name));
  let h = pushCard();
  if (!S.challenges.length) h += '<div class="card empty">This group isn’t showing any challenges yet. Add one in the Group tab.</div>';
  else if (!list.length) h += '<div class="card empty">Nothing this season.</div>';
  for (const c of list) {
    const ch = S.byId[c.challenge_id], { st, len, done, label } = progress(c);
    h += `<div class="card"><div class="meta"><div><h3>${esc(c.name)}</h3><div class="sub">${c.thing ? esc(c.thing) + ' · ' : ''}${fmt(c.start)} to ${fmt(c.end)}${c.recurring ? ' · every year' : ''}</div></div>
      <div class="sub" style="text-align:right">${label}<br>${c.players.length ? survivors(c).length + ' still in' : ''}</div></div>
      <div class="bar"><i style="width:${len ? done / len * 100 : 0}%"></i></div>`;
    const ppl = [...c.players].sort((a, b) => { if (!a.out && b.out) return -1; if (a.out && !b.out) return 1; if (a.out && b.out) return b.out.date.localeCompare(a.out.date); return a.name.localeCompare(b.name); });
    if (!ppl.length) h += '<div class="empty">Nobody here is playing this one.</div>';
    for (const p of ppl) {
      let btn = '';
      if (p.out) btn = `<button class="btn small" data-act="undo" data-c="${esc(c.challenge_id)}" data-y="${c.year}" data-s="${esc(p.subject)}">Undo</button>`;
      else if (st !== 'upcoming') btn = `<button class="btn small danger" data-act="out" data-c="${esc(c.challenge_id)}" data-y="${c.year}" data-s="${esc(p.subject)}">${p.mine ? 'I heard it' : 'Got them'}</button>`;
      h += `<div class="row"><div class="name"><strong>${esc(p.name)}</strong>${p.mine ? ' <span class="note">(you)</span>' : ''}${p.out && p.out.note ? `<div class="note">${esc(p.out.note)}</div>` : ''}</div>${outPill(p.out, st)}${btn}</div>`;
    }
    // Your place on this board: join if you don't play it; quiet links to hide or show yourself here.
    if (st !== 'over' && ch) {
      if (!ch.playing) h += `<div class="actions" style="justify-content:flex-start"><button class="btn small primary" data-act="join" data-c="${esc(ch.id)}">Join this challenge</button></div>`;
      else if (ch.hidden) h += `<p class="note">You’re playing this but hidden on this board. <button class="linkbtn" data-act="unhide" data-c="${esc(ch.id)}">Show me here</button></p>`;
      else h += `<p class="note" style="text-align:right;margin-bottom:0"><button class="linkbtn" data-act="hide" data-c="${esc(ch.id)}">Don’t show me here</button></p>`;
    }
    h += '</div>';
  }
  return h;
}

function allTime() {
  const over = S.instances.filter(c => status(c) === 'over');
  const board = new Map();
  for (const c of over) for (const p of c.players) {
    const r = board.get(p.subject) || { name: p.name, wins: 0, played: 0, days: 0 };
    r.name = p.name; r.played++;
    if (!p.out) r.wins++;
    r.days += p.out ? Math.max(0, dayDiff(c.start, p.out.date)) : dayDiff(c.start, c.end) + 1;
    board.set(p.subject, r);
  }
  const rows = [...board.values()].sort((a, b) => b.wins - a.wins || b.days - a.days);
  let h = `<div class="card"><h3>Leaderboard</h3><div class="sub">Counts finished challenges only. Ties go to whoever lasted more total days.</div>`;
  if (!rows.length) h += '<div class="empty">No finished challenges yet.</div>';
  else {
    h += '<table><thead><tr><th>Name</th><th class="n">Survived</th><th class="n">Played</th><th class="n">Days lasted</th></tr></thead><tbody>';
    rows.forEach((r, i) => { h += `<tr><td>${i === 0 && r.wins ? '👑 ' : ''}${esc(r.name)}</td><td class="n">${r.wins}</td><td class="n">${r.played}</td><td class="n">${r.days}</td></tr>`; });
    h += '</tbody></table>';
  }
  h += '</div>';
  for (const ch of S.challenges) {
    const insts = S.instances.filter(c => c.challenge_id === ch.id).sort((a, b) => b.year - a.year);
    h += `<div class="card"><h3>${esc(ch.name)}</h3>`;
    for (const c of insts) {
      const st = status(c), sv = survivors(c).map(p => p.name);
      h += `<div class="row"><div class="name">${esc(c.season)}</div><div class="sub" style="text-align:right">${st === 'over' ? (sv.length ? 'Survived: ' + esc(sv.join(', ')) : 'Nobody made it') : st === 'live' ? 'In progress' : 'Not started'}</div></div>`;
    }
    h += '</div>';
  }
  return h;
}

function setup() {
  const link = location.origin + '/join/' + S.invite_code;
  let h = `<div class="card"><h3>Invite people</h3><div class="sub">Send this link. Anyone who opens it can make an account and join.</div>
    <div style="display:flex;gap:8px;margin-top:10px"><input readonly id="shareLink" value="${esc(link)}"><button class="btn" data-act="copyLink">Copy</button></div>
    ${isOwner() ? '<div class="actions" style="justify-content:flex-start"><button class="btn small" data-act="resetInvite">Make a new link</button></div>' : ''}</div>`;
  h += `<div class="card"><div class="meta"><div><h3>Challenges on this board</h3><div class="sub">Results belong to each player, so they match on every board.</div></div><button class="btn small primary" data-act="addToGroup">+ Add</button></div>`;
  if (!S.challenges.length) h += '<div class="empty">None yet.</div>';
  for (const c of S.challenges) h += `<div class="row"><div class="name"><strong>${esc(c.name)}</strong><div class="note">${esc(c.rule)}${c.playing ? '' : ' · you’re not playing'}</div></div>
    ${c.mine ? `<button class="btn small" data-act="editCh" data-c="${esc(c.id)}">Edit</button>` : ''}${isOwner() ? `<button class="btn small danger" data-act="removeCh" data-c="${esc(c.id)}">Remove</button>` : ''}</div>`;
  h += '</div><div class="card"><h3>Members</h3><div class="sub">People with accounts in this group.</div>';
  for (const m of S.members) {
    const self = m.id === S.me;
    let btns = '';
    if (isOwner() && !self) btns = `<button class="btn small" data-act="role" data-u="${m.id}" data-r="${m.role === 'owner' ? 'member' : 'owner'}">${m.role === 'owner' ? 'Make member' : 'Make owner'}</button><button class="btn small danger" data-act="removeMember" data-u="${m.id}">Remove</button>`;
    h += `<div class="row"><div class="name"><strong>${esc(m.name)}</strong>${self ? ' <span class="note">(you)</span>' : ''}<div class="note">${m.role === 'owner' ? 'Owner' : 'Member'}</div></div>${btns}</div>`;
  }
  h += `</div><div class="card"><div class="meta"><div><h3>Players without accounts</h3><div class="sub">Like kids. They play every challenge on this board.</div></div><button class="btn small primary" data-act="addKid">+ Add</button></div>`;
  if (!S.kids.length) h += '<div class="empty">None.</div>';
  for (const k of S.kids) h += `<div class="row"><div class="name">${esc(k.name)}</div><button class="btn small" data-act="renameKid" data-k="${k.id}">Rename</button>${isOwner() ? `<button class="btn small danger" data-act="delKid" data-k="${k.id}">Remove</button>` : ''}</div>`;
  h += `</div><div class="card"><h3>Group settings</h3>
    ${isOwner() ? `<label for="gname">Group name</label><input id="gname" maxlength="80" value="${esc(S.name)}">` : ''}
    <div class="actions" style="justify-content:flex-start"><button class="btn danger" data-act="leave">Leave group</button>${isOwner() ? '<button class="btn danger" data-act="deleteGroup">Delete group</button>' : ''}</div></div>`;
  return h;
}
function addToGroupDialog() {
  ask(`<h3 style="margin-top:0">Add a challenge</h3>
    ${S.addable.length ? `<div class="sub">Your challenges that aren’t on this board yet:</div>${S.addable.map(c => `<label style="display:flex;gap:10px;align-items:center;color:var(--ink);margin:10px 0"><input type="checkbox" name="c" value="${esc(c.id)}" style="width:auto"> ${esc(c.name)}</label>`).join('')}` : '<div class="sub">All your challenges are already on this board.</div>'}
    <div class="actions" style="justify-content:flex-start"><button type="button" class="btn" id="makeNew">Make a new challenge</button></div>`,
    async fd => { for (const id of fd.getAll('c')) await api('POST', `/groups/${S.id}/challenges`, { challenge_id: id }).catch(e => alert(e.message)); load(await api('GET', `/groups/${S.id}`)); },
    'Add');
  $('#makeNew').onclick = () => { dlg.close(); challengeDialog(null, S.id); };
}

/* ---------- notifications ---------- */
const pushSupported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const isStandalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
let pushOn = false, pushHidden = localStorage.getItem('holdout-push-hidden') === '1';
function b64ToBytes(s) {
  const pad = '='.repeat((4 - s.length % 4) % 4), raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
async function checkPush() {
  if (!pushSupported || Notification.permission !== 'granted') return false;
  const reg = await navigator.serviceWorker.ready;
  return !!(await reg.pushManager.getSubscription());
}
async function enablePush() {
  if (isIOS && !isStandalone) { alert('On iPhone and iPad, add this app to your Home Screen first (Share, then Add to Home Screen), then open it from there and turn on notifications.'); return; }
  if (!pushSupported) { alert('This browser doesn’t support notifications.'); return; }
  const { key } = await api('GET', '/push/key');
  if (!key) { alert('Notifications aren’t set up on this server yet.'); return; }
  if (await Notification.requestPermission() !== 'granted') { alert('Notifications are blocked. You can allow them in your browser’s site settings.'); return; }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
  await api('POST', '/push/subscriptions', sub.toJSON());
  pushOn = true;
}
async function disablePush() {
  if (!pushSupported) return;
  const reg = await navigator.serviceWorker.ready, sub = await reg.pushManager.getSubscription();
  if (sub) { await api('POST', '/push/unsubscribe', { endpoint: sub.endpoint }).catch(() => {}); await sub.unsubscribe(); }
  pushOn = false;
}
function pushCard() {
  if (pushOn || pushHidden || !(pushSupported || isIOS)) return '';
  return `<div class="card"><div class="meta"><div><h3>Get notified</h3><div class="sub">Find out when someone’s out, when a challenge starts, and who survived.</div></div></div>
    <div class="actions" style="justify-content:flex-start"><button class="btn primary" data-act="pushOn">Turn on notifications</button><button class="btn" data-act="pushHide">Not now</button></div></div>`;
}

/* ---------- dialogs ---------- */
const dlg = $('#dlg'), form = $('#dlgForm');
function ask(html, onOk, okLabel = 'Save') {
  form.oninput = form.onchange = null;
  form.innerHTML = html + `<div class="actions"><button class="btn" value="cancel" formnovalidate>Cancel</button><button class="btn primary" value="ok">${okLabel}</button></div>`;
  dlg.onclose = () => { if (dlg.returnValue === 'ok') onOk(new FormData(form)); };
  dlg.returnValue = ''; dlg.showModal();
  const f = form.querySelector('input:not([type=checkbox]),textarea'); if (f) f.focus();
}
function outDialog(name, c, onOk) {
  ask(`<h3 style="margin-top:0">${name === 'You' ? 'You heard it' : esc(name) + ' is out'}</h3><div class="sub">${esc(c.name)}</div>
    <label>When</label><input type="date" name="date" value="${today() < c.end ? today() : esc(c.end)}" min="${esc(c.start)}" max="${esc(c.end)}" required>
    <label>Where (optional)</label><input name="note" maxlength="200" placeholder="Grocery store, car radio…">`,
    fd => onOk({ date: fd.get('date'), note: fd.get('note').trim() }), 'Mark out');
}
function accountDialog() {
  ask(`<h3 style="margin-top:0">Your account</h3><div class="sub">${esc(ME.email)}</div>
    <label>Name</label><input name="name" required maxlength="60" value="${esc(ME.name)}">
    ${pushSupported || isIOS ? `<label>Notifications on this device</label><button type="button" class="btn" id="pushToggle">${pushOn ? 'Turn off notifications' : 'Turn on notifications'}</button>` : ''}
    <label>Current password (only to change it)</label><input name="current" type="password" autocomplete="current-password">
    <label>New password</label><input name="new" type="password" minlength="8" autocomplete="new-password">
    <div class="actions" style="justify-content:flex-start"><button type="button" class="btn danger" id="signOut">Sign out</button></div>`,
    async fd => {
      try {
        if (fd.get('name').trim() !== ME.name) ME = await api('PATCH', '/me', { name: fd.get('name').trim() });
        if (fd.get('new')) { await api('POST', '/me/password', { current: fd.get('current'), new: fd.get('new') }); alert('Password changed. Your other devices are signed out.'); }
        header(S ? S.name : '');
      } catch (e) { alert(e.message); }
    });
  if ($('#pushToggle')) $('#pushToggle').onclick = async e => {
    try { if (pushOn) await disablePush(); else await enablePush(); e.target.textContent = pushOn ? 'Turn off notifications' : 'Turn on notifications'; if (S) render(); }
    catch (err) { alert(err.message || 'Couldn’t change notifications.'); }
  };
  $('#signOut').onclick = async () => { await disablePush().catch(() => {}); await api('POST', '/auth/logout', {}); go('/'); };
}

document.addEventListener('click', e => {
  const t = e.target.closest('[data-tab]');
  if (t) { tab = t.dataset.tab; render(); return; }
  const b = e.target.closest('[data-act]'); if (!b) return;
  const a = b.dataset.act, d = b.dataset;
  // Anywhere
  if (a === 'account') return accountDialog();
  if (a === 'pushOn') { enablePush().then(() => (S ? render() : home()), err => alert(err.message || 'Couldn’t turn on notifications.')); return; }
  if (a === 'pushHide') { pushHidden = true; localStorage.setItem('holdout-push-hidden', '1'); S ? render() : home(); return; }
  if (a === 'newChallenge') return challengeDialog(null);
  if (a === 'newGroup') return newGroupDialog();
  if (a === 'addBack') return addBackDialog();
  if (a === 'chMenu') return challengeMenu(ME.challenges.find(c => c.id === d.c));
  if (a === 'rejoin') { api('PUT', `/challenges/${d.c}/play`, { playing: true }).then(reloadMe, err => alert(err.message)); return; }
  if (a === 'myOut' || a === 'myUndo') {
    const c = ME.challenges.find(x => x.id === d.c), url = resultUrl(c.id, c.current.year, ME.subject);
    if (a === 'myUndo') { api('DELETE', url).then(reloadMe, err => alert(err.message)); return; }
    return outDialog('You', c.current, body => api('PUT', url, body).then(reloadMe, err => alert(err.message)));
  }
  if (!S) return;
  // In a group
  const m = S.members.find(x => x.id === d.u), k = S.kids.find(x => x.id === d.k), ch = S.byId[d.c];
  if (a === 'out' || a === 'undo') {
    const inst = S.instances.find(x => x.challenge_id === d.c && String(x.year) === d.y), pl = inst && inst.players.find(x => x.subject === d.s);
    if (!pl) return;
    const url = resultUrl(d.c, inst.year, pl.subject);
    if (a === 'undo') return call('DELETE', url);
    return outDialog(pl.mine ? 'You' : pl.name, inst, body => call('PUT', url, body));
  }
  if (a === 'join') return call('PUT', `/challenges/${d.c}/play`, { playing: true }).then(reloadMe);
  if (a === 'hide') return call('PUT', `/groups/${S.id}/challenges/${d.c}/hidden`, { hidden: true });
  if (a === 'unhide') return call('PUT', `/groups/${S.id}/challenges/${d.c}/hidden`, { hidden: false });
  if (a === 'addToGroup') return addToGroupDialog();
  if (a === 'editCh') return challengeDialog(ch);
  if (a === 'removeCh' && confirm(`Take ${ch.name} off this board? Everyone’s results stay with them.`)) return call('DELETE', `/groups/${S.id}/challenges/${d.c}`);
  if (a === 'addKid') ask('<h3 style="margin-top:0">Add a player without an account</h3><label>Name</label><input name="name" required maxlength="60">', fd => act('POST', '/kids', { name: fd.get('name').trim() }), 'Add');
  if (a === 'renameKid') ask(`<h3 style="margin-top:0">Rename</h3><label>Name</label><input name="name" required maxlength="60" value="${esc(k.name)}">`, fd => act('PATCH', `/kids/${k.id}`, { name: fd.get('name').trim() }));
  if (a === 'delKid' && confirm(`Remove ${k.name} and all their results?`)) act('DELETE', `/kids/${k.id}`);
  if (a === 'copyLink') { const i = $('#shareLink'); i.select(); (navigator.clipboard ? navigator.clipboard.writeText(i.value) : Promise.reject()).then(() => { b.textContent = 'Copied'; }, () => document.execCommand('copy')); }
  if (a === 'resetInvite' && confirm('Make a new join link? The old one will stop working.')) act('POST', '/invite', {});
  if (a === 'role') act('PATCH', `/members/${m.id}`, { role: d.r });
  if (a === 'removeMember' && confirm(`Remove ${m.name} from the group? Their results stay with them.`)) act('DELETE', `/members/${m.id}`);
  if (a === 'leave' && confirm('Leave this group? Your results stay with you.')) api('DELETE', `/groups/${S.id}/members/${S.me}`).then(() => go('/'), err => alert(err.message));
  if (a === 'deleteGroup' && confirm(`Delete ${S.name} for everyone? Everyone keeps their own results.`)) api('DELETE', `/groups/${S.id}`).then(() => go('/'), err => alert(err.message));
});
document.addEventListener('change', e => { if (e.target.id === 'gname') { const g = e.target.value.trim(); if (g && g !== S.name) act('PATCH', '', { name: g }); } });

/* ---------- start ---------- */
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
(async () => {
  const token = new URLSearchParams(location.search).get('token');
  if (path === '/verify' && token) return verifyView(token);
  if (path === '/reset' && token) return resetView(token);
  try { ME = await api('GET', '/me'); } catch (e) { ME = null; }
  if (joinMatch) return joinView(joinMatch[1]);
  if (!ME) return authView(() => go(location.pathname));
  pushOn = await checkPush().catch(() => false);
  if (!groupMatch) return home();
  try { load(await api('GET', '/groups/' + groupMatch[1])); }
  catch (e) { header(''); $('#view').innerHTML = '<div class="card empty">You’re not in that group, or it no longer exists. <a href="/">See your groups</a>.</div>'; return; }
  setInterval(() => { if (document.visibilityState === 'visible') refresh(); }, 15000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') refresh(); });
})();
})();
