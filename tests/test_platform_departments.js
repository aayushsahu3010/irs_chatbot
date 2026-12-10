'use strict';

/**
 * Department platform, phase 2 (core/05_webui/nodejs/platform/): department
 * accounts and the department panel (/dept/<short name>/).
 *
 *   · the CHiPS admin creates a department's accounts, blocks, resets, deletes
 *   · department admins sign in with their own session — never valid as a bot
 *     session, never valid for another department
 *   · a department sees and changes only its own files and accounts (another
 *     department's file or account id is "not found")
 *   · a block, a role change or a password reset takes effect on the next request;
 *     a department admin cannot block, demote or delete their own account
 *   · sign-in: same answer for an unknown name and a wrong password, blocked only
 *     said after the right password, attempts limited
 *   · uploads from the panel count against the same storage
 *
 * Run:  node tests/test_platform_departments.js
 *
 * Runs on the in-memory stand-in for platform/store.js, and AGAIN on PostgreSQL
 * when a database is configured (DATABASE_URL or PG* vars) — throwaway departments
 * named test-dept-*, deleted at the end.
 */

const assert = require('assert');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

process.env.JWT_SECRET = process.env.JWT_SECRET || 'test-secret-not-used-in-production';
process.env.LOGIN_MAX_ATTEMPTS = '5';

const NODE = path.join(__dirname, '..', 'core', '05_webui', 'nodejs');
const express = require(path.join(NODE, 'node_modules', 'express'));
const { createPlatform, CHUNK_BYTES } = require(path.join(NODE, 'platform', 'routes'));
const session = require(path.join(NODE, 'platform', 'session'));
const gadAuth = require(path.join(NODE, 'gad', 'auth'));
const db = require(path.join(NODE, 'gad', 'db'));
const { memoryStore } = require('./test_platform');

const passed = [];
function ok(cond, label) {
  assert.ok(cond, label);
  passed.push(label);
  console.log(`PASS: ${label}`);
}

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'platform-dept-'));
const MB = 1024 * 1024;
const pdf = (extra) => Buffer.concat([Buffer.from('%PDF-1.7\n'), crypto.randomBytes(extra), Buffer.from('\n%%EOF\n')]);
let ipSeq = 0;
const freshIp = () => `10.9.${Math.floor(++ipSeq / 250)}.${(ipSeq % 250) + 1}`;

async function serve(platform) {
  const app = express();
  app.set('trust proxy', true);                 // tests give each sign-in its own address
  app.use('/api/platform', (req, _res, next) => { req.gadUser = { username: 'chief', role: 'admin' }; next(); }, platform.router);
  app.use('/dept', platform.deptRouter);
  const srv = app.listen(0);
  await new Promise((r) => srv.once('listening', r));
  const base = `http://127.0.0.1:${srv.address().port}`;
  async function call(method, p, body, { cookie, plain = false, ip } = {}) {
    const opts = { method, headers: { 'x-forwarded-for': ip || freshIp() }, redirect: 'manual' };
    if (cookie) opts.headers.cookie = cookie;
    if (body !== undefined) {
      opts.headers['content-type'] = 'application/json';
      opts.body = JSON.stringify(plain ? body : { b64: Buffer.from(JSON.stringify(body)).toString('base64') });
    }
    const res = await fetch(base + p, opts);
    const out = { status: res.status, headers: res.headers, setCookie: res.headers.getSetCookie() };
    const type = res.headers.get('content-type') || '';
    if (type.includes('json')) out.body = await res.json();
    else out.text = await res.text();
    return out;
  }
  return { call, close: () => srv.close() };
}

/** Sign in; returns the cookie ("name=value") or the failed response. */
async function signIn(api, slug, username, password, ip) {
  const r = await api.call('POST', `/dept/${slug}/api/login`, { username, password }, { ip });
  if (r.status !== 200) return { r };
  const c = r.setCookie.find((s) => /^dept\d+_session=/.test(s));
  return { r, cookie: c.split(';')[0], raw: c };
}

async function uploadVia(api, prefix, cookie, name, bytes) {
  const start = await api.call('POST', `${prefix}/files`, { name, size: bytes.length }, { cookie });
  if (start.status !== 201) return start;
  const at = `${prefix}/files/${start.body.file.id}`;
  for (let off = 0; off < bytes.length; off += CHUNK_BYTES) {
    const r = await api.call('PUT', `${at}/chunk`, { offset: off, data: bytes.subarray(off, off + CHUNK_BYTES).toString('base64') }, { cookie, plain: true });
    if (r.status !== 200) return r;
  }
  return api.call('POST', `${at}/finish`, undefined, { cookie });
}

async function scenario(label, store, isMemory) {
  const root = fs.mkdtempSync(path.join(TMP, 'root-'));
  const platform = createPlatform({ store, root, enabled: true, haveDatabase: () => true });
  await platform.init();
  const api = await serve(platform);
  const tag = crypto.randomBytes(3).toString('hex');
  const L = (s) => `[${label}] ${s}`;
  const made = [];
  try {
    // ── the CHiPS admin sets up two departments and their admins
    const A = (await api.call('POST', '/api/platform/departments', { name: `Test Dept ${tag} Alpha`, quotaBytes: 6 * MB })).body.department;
    const B = (await api.call('POST', '/api/platform/departments', { name: `Test Dept ${tag} Beta`, quotaBytes: 6 * MB })).body.department;
    made.push(A.id, B.id);
    const users = (d) => `/api/platform/departments/${d.id}/users`;
    const aAdmin = await api.call('POST', users(A), { username: 'Alpha.Admin', password: 'alpha-pass-1', role: 'admin' });
    ok(aAdmin.status === 201 && aAdmin.body.user.username === 'alpha.admin' && aAdmin.body.user.role === 'admin'
       && aAdmin.body.user.createdBy === 'chief (CHiPS)' && !('passwordHash' in aAdmin.body.user),
    L('CHiPS creates a department admin (name lower-cased, no password hash in replies)'));
    const bad = await Promise.all([
      api.call('POST', users(A), { username: 'ab', password: 'long-enough', role: 'admin' }),
      api.call('POST', users(A), { username: 'has space', password: 'long-enough', role: 'admin' }),
      api.call('POST', users(A), { username: 'shortpw', password: 'short', role: 'admin' }),
      api.call('POST', users(A), { username: 'norole', password: 'long-enough', role: 'root' }),
      api.call('POST', users(A), { username: 'alpha.admin', password: 'long-enough', role: 'user' }),
    ]);
    ok(bad.map((r) => r.status).join(',') === '400,400,400,400,409', L('account checks: name, password length, role, taken name'));
    const bAdmin = await api.call('POST', users(B), { username: 'alpha.admin', password: 'beta-pass-1', role: 'admin' });
    ok(bAdmin.status === 201, L('the same username may exist in another department'));
    const list = (await api.call('GET', '/api/platform/departments')).body.departments;
    ok(list.find((d) => d.id === A.id).userCount === 1, L('departments list counts accounts'));

    // ── pages
    const noSlash = await api.call('GET', `/dept/${A.slug}`);
    const noSession = await api.call('GET', `/dept/${A.slug}/`);
    const loginPage = await api.call('GET', `/dept/${A.slug}/login`);
    const unknown = await api.call('GET', '/dept/no-such-dept/login');
    const info = await api.call('GET', `/dept/${A.slug}/api/info`);
    ok(noSlash.status === 302 && noSlash.headers.get('location') === `${A.slug}/`
       && noSession.status === 302 && noSession.headers.get('location') === 'login'
       && loginPage.status === 200 && /Department sign-in/.test(loginPage.text)
       && unknown.status === 404 && info.body.department.name === A.name && !('quotaBytes' in info.body.department),
    L('pages: trailing slash, sign-in redirect (relative), sign-in page, unknown department 404, public info is the name only'));

    // ── signing in
    const wrongPw = await signIn(api, A.slug, 'alpha.admin', 'not-the-password');
    const noUser = await signIn(api, A.slug, 'nobody', 'not-the-password');
    ok(wrongPw.r.status === 401 && noUser.r.status === 401 && wrongPw.r.body.error === noUser.r.body.error,
      L('sign-in: a wrong password and an unknown name get the same answer'));
    const crossDept = await signIn(api, B.slug, 'alpha.admin', 'alpha-pass-1');
    ok(crossDept.r.status === 401, L('sign-in: department A’s password does not open department B (same username)'));
    const a1 = await signIn(api, A.slug, 'Alpha.Admin', 'alpha-pass-1');
    ok(a1.r.status === 200 && a1.cookie.startsWith(`dept${A.id}_session=`) && /HttpOnly/i.test(a1.raw) && /SameSite=Lax/i.test(a1.raw),
      L('sign-in: a session cookie for this department, HttpOnly and SameSite'));
    const me = await api.call('GET', `/dept/${A.slug}/api/session`, undefined, { cookie: a1.cookie });
    const panel = await api.call('GET', `/dept/${A.slug}/`, undefined, { cookie: a1.cookie });
    ok(me.body.user.username === 'alpha.admin' && me.body.department.id === A.id && panel.status === 200 && /<title>Department assistant<\/title>/.test(panel.text),
      L('signed in: session says who, the panel page is served'));

    // ── sessions cannot be moved or forged
    const token = decodeURIComponent(a1.cookie.split('=').slice(1).join('='));
    const asB = `dept${B.id}_session=${encodeURIComponent(token)}`;
    const onB = await api.call('GET', `/dept/${B.slug}/api/session`, undefined, { cookie: asB });
    const [body, sig] = token.split('.');
    const forged = Buffer.from(JSON.stringify({ ...JSON.parse(Buffer.from(body, 'base64url')), u: 999 })).toString('base64url');
    const tampered = await api.call('GET', `/dept/${A.slug}/api/session`, undefined, { cookie: `dept${A.id}_session=${forged}.${sig}` });
    const botToken = gadAuth.issueToken({ username: 'alpha.admin', role: 'admin' });
    const botAsDept = await api.call('GET', `/dept/${A.slug}/api/session`, undefined, { cookie: `dept${A.id}_session=${encodeURIComponent(botToken)}` });
    ok(onB.status === 401 && tampered.status === 401 && botAsDept.status === 401,
      L('session: not valid for another department, not after tampering, and a bot session is no department session'));
    ok(gadAuth.verifyToken(token) === null && session.verify(botToken, A.id) === null,
      L('session: a department session is refused by the bot’s own login check (separate key)'));

    // ── files from the panel, in the department's storage
    const aFiles = `/dept/${A.slug}/api`;
    const big = pdf(CHUNK_BYTES + 100 * 1024);
    const up = await uploadVia(api, aFiles, a1.cookie, 'Circular 12.pdf', big);
    ok(up.status === 200 && up.body.file.uploadedBy === 'alpha.admin' && up.body.file.departmentId === A.id,
      L('panel: a two-piece upload, recorded as the department admin’s'));
    const listed = (await api.call('GET', `${aFiles}/files`, undefined, { cookie: a1.cookie })).body;
    ok(listed.files.length === 1 && listed.department.usedBytes === big.length && listed.limits.types.length > 0,
      L('panel: the list shows the file, the storage used and the allowed types'));
    const full = await api.call('POST', `${aFiles}/files`, { name: 'more.pdf', size: 6 * MB - big.length + 1 }, { cookie: a1.cookie });
    ok(full.status === 413 && full.body.freeBytes === 6 * MB - big.length, L('panel: past the storage is refused, as for CHiPS'));
    const chipsSees = (await api.call('GET', `/api/platform/departments/${A.id}/files`)).body;
    ok(chipsSees.files.some((f) => f.id === up.body.file.id), L('CHiPS sees the files the department added'));

    // ── department B cannot reach department A
    const b1 = await signIn(api, B.slug, 'alpha.admin', 'beta-pass-1');
    const bp = `/dept/${B.slug}/api`;
    const fid = up.body.file.id;
    const reach = await Promise.all([
      api.call('GET', `${bp}/files/${fid}/download`, undefined, { cookie: b1.cookie }),
      api.call('DELETE', `${bp}/files/${fid}`, undefined, { cookie: b1.cookie }),
      api.call('POST', `${bp}/files/${fid}/finish`, undefined, { cookie: b1.cookie }),
      api.call('PUT', `${bp}/files/${fid}/chunk`, { offset: 0, data: 'AAAA' }, { cookie: b1.cookie, plain: true }),
      api.call('PATCH', `${bp}/users/${aAdmin.body.user.id}`, { status: 'blocked' }, { cookie: b1.cookie }),
      api.call('DELETE', `${bp}/users/${aAdmin.body.user.id}`, undefined, { cookie: b1.cookie }),
    ]);
    const bList = (await api.call('GET', `${bp}/files`, undefined, { cookie: b1.cookie })).body;
    const stillThere = (await api.call('GET', `${aFiles}/files`, undefined, { cookie: a1.cookie })).body;
    ok(reach.every((r) => r.status === 404) && bList.files.length === 0 && stillThere.files.length === 1
       && (await api.call('GET', `${aFiles}/session`, undefined, { cookie: a1.cookie })).body.user.status === 'active',
    L('isolation: department B gets "not found" for A’s file and account ids, and changes nothing'));
    const dl = await api.call('GET', `${aFiles}/files/${fid}/download`, undefined, { cookie: a1.cookie });
    ok(dl.status === 200 && /attachment/.test(dl.headers.get('content-disposition')), L('panel: its own file downloads'));

    // ── accounts from the panel
    const ap = `${aFiles}/users`;
    const clerk = await api.call('POST', ap, { username: 'clerk', password: 'clerk-pass-1', role: 'user' }, { cookie: a1.cookie });
    const second = await api.call('POST', ap, { username: 'second', password: 'second-pass-1', role: 'admin' }, { cookie: a1.cookie });
    ok(clerk.status === 201 && clerk.body.user.createdBy === 'alpha.admin' && second.status === 201,
      L('panel: the department admin adds a user and another admin'));
    const usersList = (await api.call('GET', ap, undefined, { cookie: a1.cookie })).body;
    ok(usersList.users.length === 3 && usersList.me === aAdmin.body.user.id, L('panel: lists its accounts and marks “me”'));
    const self = await Promise.all([
      api.call('PATCH', `${ap}/${aAdmin.body.user.id}`, { status: 'blocked' }, { cookie: a1.cookie }),
      api.call('PATCH', `${ap}/${aAdmin.body.user.id}`, { role: 'user' }, { cookie: a1.cookie }),
      api.call('DELETE', `${ap}/${aAdmin.body.user.id}`, undefined, { cookie: a1.cookie }),
    ]);
    ok(self.every((r) => r.status === 409 && /your own account/.test(r.body.error)),
      L('panel: a department admin cannot block, demote or delete their own account'));

    const c1 = await signIn(api, A.slug, 'clerk', 'clerk-pass-1');
    const clerkFiles = await api.call('GET', `${aFiles}/files`, undefined, { cookie: c1.cookie });
    const clerkPage = await api.call('GET', `/dept/${A.slug}/`, undefined, { cookie: c1.cookie });
    ok(c1.r.status === 200 && clerkFiles.status === 403 && clerkPage.status === 200,
      L('a user account signs in but cannot use the panel’s files or accounts'));

    // block: at once, and unblocking does not bring the old session back
    const s1 = await signIn(api, A.slug, 'second', 'second-pass-1');
    await api.call('PATCH', `${ap}/${second.body.user.id}`, { status: 'blocked' }, { cookie: a1.cookie });
    const afterBlock = await api.call('GET', `${aFiles}/session`, undefined, { cookie: s1.cookie });
    const blockedRight = await signIn(api, A.slug, 'second', 'second-pass-1');
    const blockedWrong = await signIn(api, A.slug, 'second', 'wrong-password');
    ok(afterBlock.status === 401 && blockedRight.r.status === 403 && /blocked/.test(blockedRight.r.body.error)
       && blockedWrong.r.status === 401 && !/blocked/.test(blockedWrong.r.body.error),
    L('block: the session ends at once; “blocked” is said only after the right password'));
    await api.call('PATCH', `${ap}/${second.body.user.id}`, { status: 'active' }, { cookie: a1.cookie });
    const oldAgain = await api.call('GET', `${aFiles}/session`, undefined, { cookie: s1.cookie });
    const s2 = await signIn(api, A.slug, 'second', 'second-pass-1');
    ok(oldAgain.status === 401 && s2.r.status === 200, L('unblock: the old session stays ended; a new sign-in works'));

    // role change takes effect on the next request
    await api.call('PATCH', `${ap}/${second.body.user.id}`, { role: 'user' }, { cookie: a1.cookie });
    const demoted = await api.call('GET', `${aFiles}/files`, undefined, { cookie: s2.cookie });
    ok(demoted.status === 403, L('a demoted admin loses the panel on the next request'));

    // password: reset by CHiPS ends sessions; own change keeps this browser
    const a2 = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-1');      // a second browser
    const reset = await api.call('PATCH', `${users(A)}/${aAdmin.body.user.id}`, { password: 'alpha-pass-2' });
    const oldSess = await api.call('GET', `${aFiles}/session`, undefined, { cookie: a1.cookie });
    const oldPw = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-1');
    const a3 = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-2');
    const a3other = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-2');   // another browser, after the reset
    ok(reset.status === 200 && oldSess.status === 401 && oldPw.r.status === 401 && a3.r.status === 200,
      L('CHiPS resets a password: old sessions end, only the new password works'));
    const wrongCur = await api.call('POST', `${aFiles}/password`, { current: 'nope-nope', next: 'alpha-pass-3' }, { cookie: a3.cookie });
    const shortNew = await api.call('POST', `${aFiles}/password`, { current: 'alpha-pass-2', next: 'short' }, { cookie: a3.cookie });
    const changed = await api.call('POST', `${aFiles}/password`, { current: 'alpha-pass-2', next: 'alpha-pass-3' }, { cookie: a3.cookie });
    const newCookie = changed.setCookie.find((s) => s.startsWith(`dept${A.id}_session=`)).split(';')[0];
    const here = await api.call('GET', `${aFiles}/session`, undefined, { cookie: newCookie });
    const elsewhere = await api.call('GET', `${aFiles}/session`, undefined, { cookie: a3other.cookie });
    ok(wrongCur.status === 400 && shortNew.status === 400 && changed.status === 200 && here.status === 200 && elsewhere.status === 401,
      L('own password change: needs the current one; this browser stays signed in, others are signed out'));

    // the CHiPS admin is not held by the self/last-admin rules
    const chipsBlock = await api.call('PATCH', `${users(A)}/${aAdmin.body.user.id}`, { status: 'blocked' });
    const lockedOut = await api.call('GET', `${aFiles}/session`, undefined, { cookie: newCookie });
    const chipsUnblock = await api.call('PATCH', `${users(A)}/${aAdmin.body.user.id}`, { status: 'active' });
    ok(chipsBlock.status === 200 && lockedOut.status === 401 && chipsUnblock.status === 200,
      L('CHiPS can block (and unblock) a department’s only admin'));

    // limits on guessing
    const ip = '10.200.0.1';
    const tries = [];
    for (let i = 0; i < 6; i++) tries.push((await signIn(api, A.slug, 'clerk', `wrong-${i}`, ip)).r.status);
    ok(tries.slice(0, 5).every((s) => s === 401) && tries[5] === 429, L('sign-in: attempts per account are limited (429)'));

    // logout
    const a4 = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-3');
    const out = await api.call('POST', `${aFiles}/logout`, undefined, { cookie: a4.cookie });
    ok(out.status === 200 && out.setCookie.some((s) => s.startsWith(`dept${A.id}_session=;`)), L('sign-out clears the cookie'));

    // disabled department: can sign in, cannot add files
    await api.call('PATCH', `/api/platform/departments/${A.id}`, { status: 'disabled' });
    const a5 = await signIn(api, A.slug, 'alpha.admin', 'alpha-pass-3');
    const noAdd = await api.call('POST', `${aFiles}/files`, { name: 'x.pdf', size: 100 }, { cookie: a5.cookie });
    ok(a5.r.status === 200 && noAdd.status === 409, L('disabled department: its admin signs in, files cannot be added'));
    await api.call('PATCH', `/api/platform/departments/${A.id}`, { status: 'active' });

    // CHiPS deletes an account; deleting a department takes its accounts
    const del = await api.call('DELETE', `${users(A)}/${clerk.body.user.id}`);
    const clerkGone = await api.call('GET', `/dept/${A.slug}/api/session`, undefined, { cookie: c1.cookie });
    ok(del.status === 200 && clerkGone.status === 401, L('CHiPS deletes an account: its session ends'));
    const delB = await api.call('DELETE', `/api/platform/departments/${B.id}`);
    const bGone = await api.call('GET', `/dept/${B.slug}/api/session`, undefined, { cookie: b1.cookie });
    ok(delB.status === 200 && bGone.status === 404, L('deleting a department removes its accounts and its panel'));
    made.splice(made.indexOf(B.id), 1);

    const stray = await api.call('GET', `/dept/${A.slug}/api/nothing-here`, undefined, { cookie: a5.cookie });
    const strayPage = await api.call('GET', `/dept/${A.slug}/nothing`);
    ok(stray.status === 404 && stray.body && strayPage.status === 404, L('unknown paths under /dept are answered there (404)'));
  } finally {
    for (const id of made) {
      const files = (await api.call('GET', `/api/platform/departments/${id}/files`)).body;
      for (const f of (files && files.files) || []) await api.call('DELETE', `/api/platform/files/${f.id}`);
      await api.call('DELETE', `/api/platform/departments/${id}`);
    }
    if (!isMemory) await db.query(`DELETE FROM departments WHERE slug LIKE $1`, [`test-dept-${tag}%`]).catch(() => {});
    platform.stop();
    api.close();
  }
}

(async () => {
  await scenario('stand-in store', memoryStore(), true);
  if (db.haveConfig()) {
    await scenario('PostgreSQL store', require(path.join(NODE, 'platform', 'store')), false);
    await db.close();
  } else {
    console.log('SKIP: PostgreSQL store (no DATABASE_URL / PG* vars) — the same scenario ran on the stand-in only');
  }
  fs.rmSync(TMP, { recursive: true, force: true });
  console.log(`\nAll ${passed.length} checks passed.`);
})().catch((err) => {
  console.error('FAIL:', err.message);
  console.error(err.stack);
  process.exit(1);
});
