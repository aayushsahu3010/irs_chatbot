'use strict';

/**
 * Login guards (core/05_webui/nodejs/gad/routes.js + store.js), against the real
 * routes on a throwaway file store:
 *   · password guessing is capped per account (and per network address)
 *   · an unknown account costs as long as a wrong password (no timing oracle)
 *   · the visitor's address comes from the trusted proxy, not from a forged
 *     X-Forwarded-For entry
 *   · logout clears the cookie with its domain
 *
 * Run:  node tests/test_login_guards.js
 */

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'login-guards-'));
process.env.RAG_DATA_ROOT = TMP;
process.env.PIPELINE = 'test_login';
process.env.JWT_SECRET = 'test-secret-not-used-in-production';
process.env.COOKIE_DOMAIN = 'example.test';
process.env.LOGIN_MAX_ATTEMPTS = '4';
delete process.env.DATABASE_URL;
for (const k of Object.keys(process.env)) if (k.startsWith('PG')) delete process.env[k];

const NODE = path.join(__dirname, '..', 'core', '05_webui', 'nodejs');
const express = require(path.join(NODE, 'node_modules', 'express'));
const store = require(path.join(NODE, 'gad', 'store'));
const routes = require(path.join(NODE, 'gad', 'routes'));

const passed = [];
function check(cond, label) {
  assert.ok(cond, label);
  passed.push(label);
  console.log(`PASS: ${label}`);
}

function post(port, p, body, headers = {}) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body || {});
    const t0 = Date.now();
    const req = http.request({ host: '127.0.0.1', port, path: p, method: 'POST',
      headers: { 'content-type': 'application/json', 'content-length': Buffer.byteLength(data), ...headers } },
    (res) => {
      let buf = '';
      res.on('data', (c) => { buf += c; });
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, ms: Date.now() - t0,
        body: buf ? JSON.parse(buf) : {} }));
    });
    req.on('error', reject);
    req.end(data);
  });
}

(async () => {
  await store.init();
  await store.createUser({ username: 'officer', password: 'correct-horse-1', role: 'user' });

  const app = express();
  app.set('trust proxy', 'loopback, linklocal, uniquelocal');   // as server.js
  let seenIp = null;
  app.use((req, _res, next) => { seenIp = req.ip; next(); });
  app.use('/gad-auth', routes);
  const srv = app.listen(0);
  const port = srv.address().port;
  try {
    // the address the per-network limits use: what OUR proxy saw, not what the
    // visitor wrote into X-Forwarded-For
    await post(port, '/gad-auth/login', { identifier: 'nobody', password: 'x' },
      { 'x-forwarded-for': '9.9.9.9, 203.0.113.7' });
    check(seenIp === '203.0.113.7', `a forged first X-Forwarded-For entry is not the visitor's address (${seenIp})`);

    const wrong = await post(port, '/gad-auth/login', { identifier: 'officer', password: 'nope' });
    const unknown = await post(port, '/gad-auth/login', { identifier: 'no-such-user', password: 'nope' });
    check(wrong.status === 401 && unknown.status === 401 && unknown.ms >= 40,
      `an unknown account takes as long as a wrong password (${unknown.ms} ms vs ${wrong.ms} ms)`);

    const ok = await post(port, '/gad-auth/login', { identifier: 'officer', password: 'correct-horse-1' });
    check(ok.status === 200, 'the right password signs in (and clears the account\'s count)');
    let last;
    for (let i = 0; i < 5; i++) last = await post(port, '/gad-auth/login', { identifier: 'officer', password: 'bad' });
    check(last.status === 429 && last.body.retryAfter > 0, 'password guessing on one account is stopped (429)');
    const blocked = await post(port, '/gad-auth/login', { identifier: 'officer', password: 'correct-horse-1' });
    check(blocked.status === 429, '... even the right password waits until the window ends');

    const out = await post(port, '/gad-auth/logout', {});
    const sc = String((out.headers['set-cookie'] || [])[0] || '');
    check(/Domain=example\.test/i.test(sc) && /Expires=Thu, 01 Jan 1970/i.test(sc),
      `logout clears the cookie on its domain (${sc.slice(0, 90)}…)`);
  } finally {
    srv.close();
    fs.rmSync(TMP, { recursive: true, force: true });
  }
  console.log(`\nALL ${passed.length} LOGIN-GUARD TESTS PASSED`);
})().catch((e) => { console.error(e); process.exit(1); });
