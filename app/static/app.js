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

/* ---------- home: my challenges and groups ---------- */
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
function myChallenges() {
  const mine = ME.yearly.filter(y => y.enrolled), removed = ME.yearly.filter(y => !y.enrolled);
  let h = `<div class="card"><h3>Your ${esc(String(ME.yearly[0].year))} challenges</h3><div class="sub">These restart every Black Friday and run through Dec 24.</div>`;
  if (!mine.length) h += '<div class="empty">You’ve removed all of the yearly challenges.</div>';
  for (const y of mine) {
    const { st, label } = progress(y);
    let btn = '';
    if (y.out) btn = `<button class="btn small" data-act="myUndo" data-k="${y.key}">Undo</button>`;
    else if (st === 'live') btn = `<button class="btn small danger" data-act="myOut" data-k="${y.key}">I heard it</button>`;
    h += `<div class="row"><div class="name"><strong>${esc(y.name)}</strong><div class="note">${esc(y.thing)} · ${label}</div>${y.out && y.out.note ? `<div class="note">${esc(y.out.note)}</div>` : ''}</div>${outPill(y.out, st)}${btn}</div>`;
  }
  h += '</div>';
  // Quiet links: removing lives under its own small link, adding back only shows when something's been removed.
  h += `<p class="note" style="margin:-4px 2px 12px">${mine.length ? '<button class="linkbtn" data-act="myManage">Remove a challenge</button>' : ''}${mine.length && removed.length ? ' · ' : ''}${removed.length ? `<button class="linkbtn" data-act="myManage">Add back ${removed.length === 1 ? esc(removed[0].name) : removed.length + ' challenges'}</button>` : ''}</p>`;
  return h;
}
function home() {
  header('');
  $('#tabs').innerHTML = '';
  let h = pushCard() + myChallenges() + '<div class="card"><h3>Your groups</h3>';
  if (!ME.groups.length) h += '<div class="empty">Play along with family or friends. Start a group below, or open a join link someone sent you.</div>';
  for (const g of ME.groups) h += `<div class="row"><div class="name"><strong>${esc(g.name)}</strong><div class="note">${g.role === 'owner' ? 'Owner' : 'Member'}</div></div><a class="btn small" href="/g/${encodeURIComponent(g.id)}">Open</a></div>`;
  h += `</div><div class="card"><h3>Start a group</h3><div class="sub">Your yearly challenges come along automatically. You’ll get a join link to send to your people.</div>
    <form id="newGroup"><label>Group name</label><input name="name" required maxlength="80" placeholder="The Boone family">
    <div class="actions" style="justify-content:flex-start"><button class="btn primary">Create group</button></div></form></div>`;
  $('#view').innerHTML = h;
  $('#newGroup').onsubmit = async e => {
    e.preventDefault();
    try { const s = await api('POST', '/groups', { name: new FormData(e.target).get('name').trim() }); go('/g/' + s.id); }
    catch (err) { alert(err.message); }
  };
}
async function reloadMe() { ME = await api('GET', '/me'); if (!S) home(); }
function manageYearly() {
  ask(`<h3 style="margin-top:0">Yearly challenges</h3><div class="sub">Untick any you don’t want to play. You can add them back here any time.</div>
    ${ME.yearly.map(y => `<label style="display:flex;gap:10px;align-items:center;color:var(--ink);margin:12px 0"><input type="checkbox" name="${y.key}" ${y.enrolled ? 'checked' : ''} style="width:auto"> ${esc(y.name)}</label>`).join('')}`,
    async fd => {
      try {
        for (const y of ME.yearly) { const want = !!fd.get(y.key); if (want !== y.enrolled) await api('PUT', '/yearly/' + y.key, { enrolled: want }); }
        await reloadMe(); if (S) load(await api('GET', `/groups/${S.id}`));
      } catch (e) { alert(e.message); }
    });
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
// Every challenge in a group, custom or yearly, as one shape: players keyed by "subject"
// ("u:<user id>" for accounts, "p:<player id>" for players without one), so the same person
// lines up across both kinds on the leaderboard.
function load(state) {
  S = state;
  const outs = {};
  for (const o of S.outs) (outs[o.challenge_id] = outs[o.challenge_id] || {})[o.person_id] = o;
  const custom = S.challenges.map(c => ({
    kind: 'c', id: 'c-' + c.id, cid: c.id, name: c.name, thing: c.thing, start: c.start, end: c.end, season: c.season,
    players: S.people.map(p => ({ subject: p.user_id ? 'u:' + p.user_id : 'p:' + p.id, pid: p.id, name: p.name, mine: p.user_id === S.me, out: (outs[c.id] || {})[p.id] || null })),
  }));
  const yearly = S.yearly.map(y => ({ ...y, kind: 'y', id: `y-${y.key}-${y.year}` }));
  S.instances = [...yearly, ...custom];
  render();
}
async function act(method, url, body) {
  try { load(await api(method, `/groups/${S.id}` + url, body)); } catch (e) { alert(e.message); }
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
  const list = S.instances.filter(c => c.season === s).sort((a, b) => a.start.localeCompare(b.start) || (a.kind === b.kind ? 0 : a.kind === 'y' ? -1 : 1) || a.name.localeCompare(b.name));
  let h = pushCard();
  if (!list.length) h += '<div class="card empty">No challenges this season yet.</div>';
  for (const c of list) {
    const { st, len, done, label } = progress(c);
    h += `<div class="card"><div class="meta"><div><h3>${esc(c.name)}</h3><div class="sub">${c.thing ? esc(c.thing) + ' · ' : ''}${fmt(c.start)} to ${fmt(c.end)}${c.kind === 'y' ? ' · every year' : ''}</div></div>
      <div class="sub" style="text-align:right">${label}<br>${c.players.length ? survivors(c).length + ' still in' : ''}</div></div>
      <div class="bar"><i style="width:${len ? done / len * 100 : 0}%"></i></div>`;
    const ppl = [...c.players].sort((a, b) => { if (!a.out && b.out) return -1; if (a.out && !b.out) return 1; if (a.out && b.out) return b.out.date.localeCompare(a.out.date); return a.name.localeCompare(b.name); });
    for (const p of ppl) {
      let btn = '';
      if (p.out) btn = `<button class="btn small" data-act="undo" data-i="${c.id}" data-s="${esc(p.subject)}">Undo</button>`;
      else if (st !== 'upcoming') btn = `<button class="btn small danger" data-act="out" data-i="${c.id}" data-s="${esc(p.subject)}">${p.mine ? 'I heard it' : 'Got them'}</button>`;
      h += `<div class="row"><div class="name"><strong>${esc(p.name)}</strong>${p.mine ? ' <span class="note">(you)</span>' : ''}${p.out && p.out.note ? `<div class="note">${esc(p.out.note)}</div>` : ''}</div>${outPill(p.out, st)}${btn}</div>`;
    }
    h += '</div>';
  }
  h += `<button class="btn" data-act="newChallenge" data-season="${esc(s)}">+ Add a challenge to ${esc(s)}</button>`;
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
  for (const n of [...new Set(S.instances.map(c => c.name))]) {
    h += `<div class="card"><h3>${esc(n)}</h3>`;
    for (const c of S.instances.filter(c => c.name === n).sort((a, b) => b.season.localeCompare(a.season))) {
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
  h += '<div class="card"><h3>Members</h3><div class="sub">People with accounts in this group.</div>';
  for (const m of S.members) {
    const self = m.id === S.me;
    let btns = '';
    if (isOwner() && !self) btns = `<button class="btn small" data-act="role" data-u="${m.id}" data-r="${m.role === 'owner' ? 'member' : 'owner'}">${m.role === 'owner' ? 'Make member' : 'Make owner'}</button><button class="btn small danger" data-act="removeMember" data-u="${m.id}">Remove</button>`;
    h += `<div class="row"><div class="name"><strong>${esc(m.name)}</strong>${self ? ' <span class="note">(you)</span>' : ''}<div class="note">${m.role === 'owner' ? 'Owner' : 'Member'}</div></div>${btns}</div>`;
  }
  h += '</div>';
  h += `<div class="card"><div class="meta"><div><h3>Players</h3><div class="sub">Add people without accounts, like kids.</div></div><button class="btn small primary" data-act="addPerson">+ Add player</button></div>`;
  for (const p of S.people) h += `<div class="row"><div class="name">${esc(p.name)}${p.user_id ? '' : ' <span class="note">(no account)</span>'}</div><button class="btn small" data-act="renamePerson" data-p="${p.id}">Rename</button>${isOwner() ? `<button class="btn small danger" data-act="delPerson" data-p="${p.id}">Remove</button>` : ''}</div>`;
  h += `</div><div class="card"><div class="meta"><h3>Challenges</h3><button class="btn small primary" data-act="newChallenge">+ New</button></div>`;
  for (const c of [...S.challenges].sort((a, b) => b.season.localeCompare(a.season) || a.name.localeCompare(b.name)))
    h += `<div class="row"><div class="name"><strong>${esc(c.name)}</strong><div class="note">${esc(c.season)} · ${fmt(c.start)} to ${fmt(c.end)}</div></div><button class="btn small" data-act="editChallenge" data-c="${c.id}">Edit</button></div>`;
  if (S.challenges.length) h += `<div style="margin-top:10px"><button class="btn" data-act="newSeason">Copy the latest season to a new season</button></div>`;
  h += '</div>';
  h += `<div class="card"><h3>Group settings</h3>
    ${isOwner() ? `<label for="gname">Group name</label><input id="gname" maxlength="80" value="${esc(S.name)}">` : ''}
    <div class="actions" style="justify-content:flex-start"><button class="btn danger" data-act="leave">Leave group</button>${isOwner() ? '<button class="btn danger" data-act="deleteGroup">Delete group</button>' : ''}</div></div>`;
  return h;
}

/* ---------- notifications ---------- */
const pushSupported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const isStandalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
let pushOn = false, pushHidden = localStorage.getItem('survive-push-hidden') === '1';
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
// The day after the fourth Thursday in November, as YYYY-MM-DD.
function blackFriday(y) {
  const nov1 = new Date(y, 10, 1).getDay(); // 0 = Sunday
  return y + '-11-' + String(1 + (4 - nov1 + 7) % 7 + 22).padStart(2, '0');
}
function challengeForm(c, season) {
  const y = season || String(new Date().getFullYear());
  const yn = /^\d{4}$/.test(y) ? Number(y) : new Date().getFullYear();
  c = c || { name: '', thing: '', start: blackFriday(yn), end: yn + '-12-24', season: y };
  return `<h3 style="margin-top:0">${c.id ? 'Edit challenge' : 'New challenge'}</h3>
  <label>Name</label><input name="name" required maxlength="100" value="${esc(c.name)}" placeholder="e.g. Whamageddon">
  <label>What you're avoiding</label><input name="thing" maxlength="200" value="${esc(c.thing)}" placeholder="A song, a word, a food, anything">
  <div class="grid2"><div><label>Starts</label><input type="date" name="start" required value="${esc(c.start)}"></div><div><label>Ends</label><input type="date" name="end" required value="${esc(c.end)}"></div></div>
  <label>Season</label><input name="season" required maxlength="40" value="${esc(c.season)}" placeholder="2026">
  ${c.id && isOwner() ? `<label style="display:flex;gap:8px;align-items:center;color:var(--out)"><input type="checkbox" name="del" style="width:auto"> Delete this challenge</label>` : ''}`;
}
const chFrom = fd => ({ name: fd.get('name').trim(), thing: fd.get('thing').trim(), start: fd.get('start'), end: fd.get('end'), season: fd.get('season').trim() });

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
  const a = b.dataset.act;
  if (a === 'account') return accountDialog();
  if (a === 'myManage') return manageYearly();
  if (a === 'myOut' || a === 'myUndo') {
    const y = ME.yearly.find(x => x.key === b.dataset.k), url = `/yearly/${y.key}/${y.year}/outs/${encodeURIComponent(y.subject)}`;
    if (a === 'myUndo') { api('DELETE', url).then(reloadMe, err => alert(err.message)); return; }
    return outDialog('You', y, body => api('PUT', url, body).then(reloadMe, err => alert(err.message)));
  }
  if (a === 'pushOn') { enablePush().then(() => S && render(), err => alert(err.message || 'Couldn’t turn on notifications.')); return; }
  if (a === 'pushHide') { pushHidden = true; localStorage.setItem('survive-push-hidden', '1'); if (S) render(); return; }
  if (!S) return;
  const c = S.challenges.find(x => x.id === b.dataset.c), p = S.people.find(x => x.id === b.dataset.p), m = S.members.find(x => x.id === b.dataset.u);
  if (a === 'out' || a === 'undo') {
    const inst = S.instances.find(x => x.id === b.dataset.i), pl = inst && inst.players.find(x => x.subject === b.dataset.s);
    if (!pl) return;
    const url = inst.kind === 'y' ? `/yearly/${inst.key}/${inst.year}/outs/${encodeURIComponent(pl.subject)}` : `/groups/${S.id}/challenges/${inst.cid}/outs/${pl.pid}`;
    const send = async (method, body) => { try { await api(method, url, body); load(await api('GET', `/groups/${S.id}`)); } catch (err) { alert(err.message); } };
    if (a === 'undo') return send('DELETE');
    return outDialog(pl.name, inst, body => send('PUT', body));
  }
  if (a === 'addPerson') ask('<h3 style="margin-top:0">Add player</h3><div class="sub">For someone without an account. People who join with the link are added for you.</div><label>Name</label><input name="name" required maxlength="60">', fd => act('POST', '/people', { name: fd.get('name').trim() }), 'Add');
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
  if (a === 'resetInvite' && confirm('Make a new join link? The old one will stop working.')) act('POST', '/invite', {});
  if (a === 'role') act('PATCH', `/members/${m.id}`, { role: b.dataset.r });
  if (a === 'removeMember' && confirm(`Remove ${m.name} from the group? Their scores stay.`)) act('DELETE', `/members/${m.id}`);
  if (a === 'leave' && confirm('Leave this group? Your scores stay with the group.'))
    api('DELETE', `/groups/${S.id}/members/${S.me}`).then(() => go('/'), e => alert(e.message));
  if (a === 'deleteGroup' && confirm(`Delete ${S.name} and every score in it for everyone? This can’t be undone.`))
    api('DELETE', `/groups/${S.id}`).then(() => go('/'), e => alert(e.message));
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
