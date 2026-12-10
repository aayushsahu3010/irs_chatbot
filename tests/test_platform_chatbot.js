'use strict';

/**
 * Department platform, phase 3: processing files into passages, and the
 * department chatbot (core/05_webui/nodejs/platform/: processing.js, chat.js,
 * retrieval.js, pyservice.js, the store's chunk + query functions).
 *
 * A stand-in for the bot's Python service (dept_service.py) replaces the models:
 * its "embedding" is a hashed bag of words, so nearest passages are the ones that
 * share words with the question — enough to test the ranking around it.
 *
 *   · processing starts only on request; each file ends done / needs_ocr / failed
 *     with its reason; a restart re-queues an interrupted file; re-processing
 *     replaces passages (no duplicates); a deleted file leaves the search at once
 *   · the chatbot searches ONLY the asking department's passages; an exact order
 *     number puts its passage first; follow-ups carry the last turns; every
 *     question is logged; a switched-off department does not answer
 *   · source documents open for the department's own accounts only
 *   · the launcher's list: active departments with something processed
 *   · pyservice: sends the internal key; a stopped service is a plain 503
 *
 * Run:  node tests/test_platform_chatbot.js
 * Runs on the in-memory stand-in store, and AGAIN on PostgreSQL + pgvector when a
 * database is configured (throwaway test-bot-* departments, deleted at the end).
 */

const assert = require('assert');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

process.env.JWT_SECRET = process.env.JWT_SECRET || 'test-secret-not-used-in-production';

const NODE = path.join(__dirname, '..', 'core', '05_webui', 'nodejs');
const express = require(path.join(NODE, 'node_modules', 'express'));
const { createPlatform } = require(path.join(NODE, 'platform', 'routes'));
const retrieval = require(path.join(NODE, 'platform', 'retrieval'));
const pyservice = require(path.join(NODE, 'platform', 'pyservice'));
const db = require(path.join(NODE, 'gad', 'db'));
const { memoryStore } = require('./test_platform');

const passed = [];
function ok(cond, label) { assert.ok(cond, label); passed.push(label); console.log(`PASS: ${label}`); }
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'platform-bot-'));

// ── retrieval (pure) ─────────────────────────────────────────────────────────
{
  const a = { id: 1, score: 0.9, sparse: { 5: 0.1 } };
  const b = { id: 2, score: 0.8, sparse: { 7: 0.9 } };
  const c = { id: 3, score: 0.7, sparse: {} };
  const merged = retrieval.mergeDense([[a, { ...b, score: 0.5 }], [{ ...b, score: 0.85 }, c]]);
  ok(merged.map((x) => x.id).join() === '1,2,3' && merged[1].score === 0.85, 'retrieval: a passage found by several variations keeps its best score');
  const h = retrieval.hybrid([a, b, c], { 7: 1 }, 0.6);
  ok(h[0].id === 2, 'retrieval: the sparse match lifts a lower dense hit (RRF, 60/40)');
  ok(retrieval.hybrid([a, b], {}, 0.6).map((x) => x.id).join() === '1,2', 'retrieval: no sparse weights → dense order');
  ok(JSON.stringify(retrieval.exactTerms('What does order F-4-1/2023 say? GAD-12, 2023, 45, क्र./1234'))
     === JSON.stringify(['F-4-1/2023', 'GAD-12', 'क्र./1234']), 'retrieval: exact identifiers, not bare numbers or years');
  ok(retrieval.withExact([a, b, c], [c, { id: 9 }, { id: 10 }]).map((x) => x.id).join() === '3,9,1,2',
    'retrieval: at most two exact-identifier passages go first, no duplicates');
}

// ── a stand-in for the Python service ────────────────────────────────────────
const words = (s) => (String(s).toLowerCase().match(/[a-z0-9ऀ-ॿ/-]{3,}/g) || []);
const hash = (w) => parseInt(crypto.createHash('md5').update(w).digest('hex').slice(0, 6), 16) % 1024;
function vec(s) {
  const v = new Array(1024).fill(0);
  for (const w of words(s)) v[hash(w)] += 1;
  v[1023] += 0.01;                                    // never all zeros
  return v;
}
const sparseOf = (s) => Object.fromEntries(words(s).map((w) => [String(hash(w)), 0.3]));

function fakePy() {
  const calls = { extract: [], encode: [], answer: [] };
  const fail = { extract: null, answer: null, delay: 0 };
  async function py(p, body) {
    if (p === '/api/dept/extract') {
      calls.extract.push(body);
      if (fail.extract) throw Object.assign(new Error(fail.extract), { status: 503 });
      const text = fs.readFileSync(body.path, 'utf8');
      if (text.includes('SCANNED')) return { status: 'needs_ocr', reason: '3 of 3 pages are scanned images', pages: 0, chunks: [] };
      if (text.includes('BROKEN')) return { status: 'failed', reason: 'The text cannot be used.', pages: 0, chunks: [] };
      const parts = text.split(/\n\n+/).filter((x) => x.trim());
      return { status: 'done', pages: parts.length, chunks: parts.map((t, i) => ({
        seq: i + 1, page_from: i + 1, page_to: i + 1, text: `# Chunk ${i + 1}\nDocument: ${body.name}\nPages: ${i + 1}\n---\n${t}`,
        context_line: body.name, section: null, dense: vec(t), sparse: sparseOf(t) })) };
    }
    if (p === '/api/dept/encode') {
      calls.encode.push(body);
      return { search_question: body.question, alpha: 0.6, dense_limit: 60, candidates: 100,
        variations: [{ text: body.question, dense: vec(body.question), sparse: sparseOf(body.question) }] };
    }
    if (p === '/api/dept/answer') {
      calls.answer.push(body);
      if (fail.delay) await new Promise((r) => setTimeout(r, fail.delay));
      if (fail.answer) throw Object.assign(new Error(fail.answer), { status: 503 });
      const top = body.candidates[0];
      return { answer: `From ${top.file_name} [1].\n\n**Sources:**\n[1] ${top.file_name}`,
        sources: [{ n: 1, file_id: top.file_id, name: top.file_name }] };
    }
    throw new Error(`unexpected ${p}`);
  }
  return { py, calls, fail };
}

async function serve(platform) {
  const app = express();
  app.set('trust proxy', true);
  app.use('/api/platform', (req, _res, next) => { req.gadUser = { username: 'chief', role: 'admin' }; next(); }, platform.router);
  app.use('/dept', platform.deptRouter);
  const srv = app.listen(0);
  await new Promise((r) => srv.once('listening', r));
  const base = `http://127.0.0.1:${srv.address().port}`;
  let ip = 0;
  async function call(method, p, body, { cookie } = {}) {
    const opts = { method, headers: { 'x-forwarded-for': `10.7.0.${(++ip % 250) + 1}` } };
    if (cookie) opts.headers.cookie = cookie;
    if (body !== undefined) {
      opts.headers['content-type'] = 'application/json';
      opts.body = JSON.stringify({ b64: Buffer.from(JSON.stringify(body)).toString('base64') });
    }
    const res = await fetch(base + p, opts);
    const type = res.headers.get('content-type') || '';
    return { status: res.status, body: type.includes('json') ? await res.json() : null, headers: res.headers };
  }
  return { call, base, close: () => srv.close() };
}

async function signIn(api, slug, username, password) {
  const res = await api.call('POST', `/dept/${slug}/api/login`, { username, password });
  assert.strictEqual(res.status, 200, `sign-in ${username}@${slug}: ${JSON.stringify(res.body)}`);
  return res.headers.get('set-cookie').split(';')[0];
}

async function scenario(label, store, isMemory) {
  const L = (s) => `[${label}] ${s}`;
  const root = fs.mkdtempSync(path.join(TMP, 'root-'));
  const fake = fakePy();
  const platform = createPlatform({ store, root, enabled: true, haveDatabase: () => true, py: fake.py });
  await platform.init();
  const api = await serve(platform);
  const apiBase = api.base;
  const tag = crypto.randomBytes(3).toString('hex');
  const made = [];
  const raw = async (method, p, payload, cookie) => {     // upload pieces go as plain JSON
    const res = await fetch(`${apiBase}${p}`, { method, headers: { 'content-type': 'application/json', cookie, 'x-forwarded-for': '10.8.0.1' }, body: JSON.stringify(payload) });
    return { status: res.status, body: await res.json() };
  };
  try {

    const mk = async (name) => (await api.call('POST', '/api/platform/departments', { name, quotaBytes: 20 * 1024 * 1024 })).body.department;
    const A = await mk(`Test Bot ${tag} Health`);
    const B = await mk(`Test Bot ${tag} Revenue`);
    made.push(A.id, B.id);
    const users = (d) => `/api/platform/departments/${d.id}/users`;
    await api.call('POST', users(A), { username: 'a.admin', password: 'a-admin-pass', role: 'admin' });
    await api.call('POST', users(A), { username: 'a.user', password: 'a-user-pass', role: 'user' });
    await api.call('POST', users(B), { username: 'b.admin', password: 'b-admin-pass', role: 'admin' });
    await api.call('POST', users(B), { username: 'b.user', password: 'b-user-pass', role: 'user' });
    const aAdmin = await signIn(api, A.slug, 'a.admin', 'a-admin-pass');
    const aUser = await signIn(api, A.slug, 'a.user', 'a-user-pass');
    const bAdmin = await signIn(api, B.slug, 'b.admin', 'b-admin-pass');
    const bUser = await signIn(api, B.slug, 'b.user', 'b-user-pass');

    const put = async (d, cookie, name, text) => {
      const bytes = Buffer.from(text);
      const s = await api.call('POST', `/dept/${d.slug}/api/files`, { name, size: bytes.length }, { cookie });
      assert.strictEqual(s.status, 201, JSON.stringify(s.body));
      const at = `/dept/${d.slug}/api/files/${s.body.file.id}`;
      const c = await raw('PUT', `${at}/chunk`, { offset: 0, data: bytes.toString('base64') }, cookie);
      assert.strictEqual(c.status, 200, JSON.stringify(c.body));
      const f = await api.call('POST', `${at}/finish`, undefined, { cookie });
      assert.strictEqual(f.status, 200, JSON.stringify(f.body));
      return f.body.file.id;
    };
    const rules = await put(A, aAdmin, 'Leave Rules.txt',
      'Earned leave is 30 days per year for every employee.\n\nCasual leave is 8 days per year and cannot be carried forward.');
    const circular = await put(A, aAdmin, 'Circular 12.txt',
      'Order F-4-1/2023 fixes the transfer season from May to June.\n\nApplications go to the district office.');
    const scan = await put(A, aAdmin, 'Old notice.txt', 'SCANNED page image');
    const broken = await put(A, aAdmin, 'Broken.txt', 'BROKEN legacy font text');
    await put(B, bAdmin, 'Land Records.txt', 'Earned leave is not mentioned here. Land mutation takes 30 days.');

    // nothing is processed on upload
    let st = (await api.call('GET', `/dept/${A.slug}/api/files`, undefined, { cookie: aAdmin })).body;
    ok(st.files.every((f) => f.processing === 'not_started') && fake.calls.extract.length === 0 && st.search.ready,
      L('uploads are stored only: nothing processed, search available'));
    const before = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'How many days of earned leave?' }, { cookie: aUser });
    ok(before.status === 200 && before.body.status === 'no_documents' && /process/.test(before.body.answer)
       && fake.calls.encode.length === 0, L('before processing the chatbot says the documents are not ready'));

    // processing: only an admin, then each file's outcome
    const userProc = await api.call('POST', `/dept/${A.slug}/api/process`, {}, { cookie: aUser });
    ok(userProc.status === 403, L('a user account cannot start processing'));
    const q = await api.call('POST', `/dept/${A.slug}/api/process`, {}, { cookie: aAdmin });
    ok(q.status === 200 && q.body.queued === 4, L('“Process new files” queues the four new files'));
    await platform.processor.whenIdle();
    st = (await api.call('GET', `/dept/${A.slug}/api/files`, undefined, { cookie: aAdmin })).body;
    const by = Object.fromEntries(st.files.map((f) => [f.id, f]));
    ok(by[rules].processing === 'done' && by[rules].chunkCount === 2 && by[circular].processing === 'done',
      L('text files: done, with their passage counts'));
    ok(by[scan].processing === 'needs_ocr' && /scanned/.test(by[scan].processingError)
       && by[broken].processing === 'failed' && /cannot be used/.test(by[broken].processingError),
    L('a scan is marked “needs OCR”, an unreadable file “failed”, each with the reason'));
    ok(st.department.readyCount === 2 && fake.calls.extract.every((c) => c.path.startsWith(root)),
      L('two files ready; the service was given paths inside the department folders'));
    const again = await api.call('POST', `/dept/${A.slug}/api/process`, {}, { cookie: aAdmin });
    ok(again.body.queued === 0, L('nothing new to process the second time'));

    // asking
    const r1 = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'How many days of earned leave per year?' }, { cookie: aUser });
    const sent = fake.calls.answer.at(-1);
    ok(r1.status === 200 && r1.body.status === 'answered' && /Leave Rules/.test(r1.body.answer)
       && r1.body.sources[0].fileId === rules, L('a user asks: answered from the matching document, with its source'));
    ok(sent.candidates[0].file_id === rules && sent.department === A.name
       && sent.candidates.every((c) => [rules, circular].includes(c.file_id)),
    L('the answer step gets the department’s own processed passages, best first'));
    const r2 = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'What does order F-4-1/2023 say?' }, { cookie: aUser });
    ok(r2.status === 200 && fake.calls.answer.at(-1).candidates[0].file_id === circular,
      L('an exact order number puts its passage first'));
    const hist = Array.from({ length: 6 }, (_, i) => ({ question: `q${i}`, answer: `a${i}` }));
    await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'and casual leave?', history: hist }, { cookie: aUser });
    const enc = fake.calls.encode.at(-1);
    ok(enc.history.length === 4 && enc.history[0].question === 'q2', L('a follow-up carries the last four turns'));
    const empty = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: '  ' }, { cookie: aUser });
    const long = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'x'.repeat(2001) }, { cookie: aUser });
    const anon = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'hello' });
    ok(empty.status === 400 && long.status === 400 && anon.status === 401, L('ask: empty / too long refused; signed-out 401'));

    // department B never sees A's passages
    const bBefore = await api.call('POST', `/dept/${B.slug}/api/ask`, { question: 'How many days of earned leave?' }, { cookie: bUser });
    ok(bBefore.body.status === 'no_documents', L('department B (nothing processed) does not answer from A’s documents'));
    await api.call('POST', `/dept/${B.slug}/api/process`, {}, { cookie: bAdmin });
    await platform.processor.whenIdle();
    await api.call('POST', `/dept/${B.slug}/api/ask`, { question: 'How many days of earned leave?' }, { cookie: bUser });
    const bSent = fake.calls.answer.at(-1);
    ok(bSent.department === B.name && bSent.candidates.length > 0
       && bSent.candidates.every((c) => ![rules, circular].includes(c.file_id)),
    L('isolation: B’s question searches only B’s passages, though A’s match it better'));

    // sources open for the department's own accounts
    const srcOwn = await fetch(`${apiBase}/dept/${A.slug}/api/sources/${rules}`, { headers: { cookie: aUser } });
    const srcOther = await fetch(`${apiBase}/dept/${B.slug}/api/sources/${rules}`, { headers: { cookie: bUser } });
    ok(srcOwn.status === 200 && (await srcOwn.text()).startsWith('Earned leave') && srcOther.status === 404,
      L('a source document opens for its department’s user, not for another department'));

    // logged
    if (isMemory) {
      const logged = store._queries.filter((x) => x.departmentId === A.id);
      ok(logged.length >= 4 && logged.some((x) => x.status === 'answered' && x.username === 'a.user' && x.sources.length)
         && logged.some((x) => x.status === 'no_documents'), L('every question is logged with its answer, sources and status'));
    } else {
      const { rows } = await db.query(`SELECT status, username, jsonb_array_length(sources) AS n FROM department_queries WHERE department_id = $1`, [A.id]);
      ok(rows.length >= 4 && rows.some((x) => x.status === 'answered' && x.username === 'a.user' && Number(x.n) > 0)
         && rows.some((x) => x.status === 'no_documents'), L('every question is logged with its answer, sources and status'));
    }

    // re-process replaces; delete removes from search
    const reproc = await api.call('POST', `/dept/${A.slug}/api/process`, { fileIds: [rules] }, { cookie: aAdmin });
    await platform.processor.whenIdle();
    st = (await api.call('GET', `/dept/${A.slug}/api/files`, undefined, { cookie: aAdmin })).body;
    ok(reproc.body.queued === 1 && st.files.find((f) => f.id === rules).chunkCount === 2 && (await store.countChunks(A.id)) === 4,
      L('“Process again” replaces a file’s passages (no duplicates)'));
    await api.call('DELETE', `/dept/${A.slug}/api/files/${rules}`, undefined, { cookie: aAdmin });
    ok((await store.countChunks(A.id)) === 2, L('a deleted file’s passages leave the search at once'));
    await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'How many days of earned leave per year?' }, { cookie: aUser });
    ok(fake.calls.answer.at(-1).candidates.every((c) => c.file_id !== rules), L('…and the next answer no longer uses it'));

    // the CHiPS admin processes too; a stopped service fails the file plainly
    const extra = await put(A, aAdmin, 'Transfers.txt', 'Transfer applications are taken in May.');
    fake.fail.extract = 'The answer service is not running.';
    const chipsProc = await api.call('POST', `/api/platform/departments/${A.id}/process`, { fileIds: [extra] });
    await platform.processor.whenIdle();
    st = (await api.call('GET', `/api/platform/departments/${A.id}/files`)).body;
    ok(chipsProc.body.queued === 1 && st.files.find((f) => f.id === extra).processing === 'failed'
       && /not running/.test(st.files.find((f) => f.id === extra).processingError),
    L('CHiPS can process a department’s files; a stopped service fails the file, saying so'));
    fake.fail.extract = null;

    // an interrupted file is picked up after a restart
    if (isMemory) {
      await store.queueFiles(A.id, [extra]);
      await store.claimNext();                        // "processing" when the server stopped
    } else {
      await db.query(`UPDATE department_files SET processing = 'processing' WHERE id = $1`, [extra]);
    }
    const restarted = createPlatform({ store, root, enabled: true, haveDatabase: () => true, py: fake.py });
    await restarted.init();
    await restarted.processor.whenIdle();
    restarted.stop();
    ok((await store.getFile(extra)).processing === 'done', L('after a restart an interrupted file is processed'));

    // one question at a time per account
    fake.fail.delay = 400;
    const later = (fn) => new Promise((r) => setTimeout(r, 100)).then(fn);
    const [p1, p2, other] = await Promise.all([
      api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'When are transfer applications taken?' }, { cookie: aUser }),
      later(() => api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'And casual leave?' }, { cookie: aUser })),
      later(() => api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'When are transfer applications taken?' }, { cookie: aAdmin })),
    ]);
    fake.fail.delay = 0;
    ok(p1.status === 200 && p2.status === 429 && /previous question/.test(p2.body.error) && other.status === 200,
      L('one question at a time per account (another account is not held up)'));

    // the answer model failing, a switched-off department
    fake.fail.answer = 'The answer model is not available right now.';
    const down = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'When are transfer applications taken?' }, { cookie: aUser });
    ok(down.status === 503 && /not available/.test(down.body.error), L('the answer model down: a plain 503 message'));
    fake.fail.answer = null;
    // the launcher: only what the CHiPS admin switched on (and active), processed or not
    let shown = (await api.call('GET', '/dept/')).body.departments.map((d) => d.slug);
    ok(!shown.includes(A.slug) && !shown.includes(B.slug), L('a processed department is not on the launcher until CHiPS switches it on'));
    const bad = await api.call('PATCH', `/api/platform/departments/${A.id}`, { listed: 'yes' });
    const onA = await api.call('PATCH', `/api/platform/departments/${A.id}`, { listed: true });
    await api.call('PATCH', `/api/platform/departments/${B.id}`, { listed: true });
    const C = (await api.call('POST', '/api/platform/departments', { name: `Test Bot ${tag} Empty`, quotaBytes: 1024 * 1024 })).body.department;
    made.push(C.id);
    await api.call('PATCH', `/api/platform/departments/${C.id}`, { listed: true });
    shown = (await api.call('GET', '/dept/')).body.departments.map((d) => d.slug);
    const cAcct = await api.call('POST', '/api/platform/departments/' + C.id + '/users', { username: 'c.user', password: 'c-user-pass', role: 'user' });
    const cUser = await signIn(api, C.slug, 'c.user', 'c-user-pass');
    const cAsk = await api.call('POST', `/dept/${C.slug}/api/ask`, { question: 'What are the leave rules?' }, { cookie: cUser });
    ok(bad.status === 400 && onA.body.department.listed === true && shown.includes(A.slug) && shown.includes(B.slug)
       && shown.includes(C.slug) && cAcct.status === 201,
    L('switched on: shown — also a department with nothing processed yet'));
    ok(cAsk.status === 200 && cAsk.body.status === 'no_documents' && /not ready/.test(cAsk.body.answer),
      L('…whose chatbot says its documents are not ready yet'));
    await api.call('PATCH', `/api/platform/departments/${B.id}`, { listed: false });
    shown = (await api.call('GET', '/dept/')).body.departments.map((d) => d.slug);
    ok(!shown.includes(B.slug) && shown.includes(A.slug), L('switched off again: hidden'));
    await api.call('PATCH', `/api/platform/departments/${B.id}`, { listed: true });

    await api.call('PATCH', `/api/platform/departments/${A.id}`, { status: 'disabled' });
    const off = await api.call('POST', `/dept/${A.slug}/api/ask`, { question: 'When are transfer applications taken?' }, { cookie: aUser });
    let dir = (await api.call('GET', '/dept/')).body.departments.map((d) => d.slug);
    ok(off.status === 403 && /switched/.test(off.body.error) && !dir.includes(A.slug) && dir.includes(B.slug),
      L('a switched-off department does not answer and leaves the launcher list'));
    await api.call('PATCH', `/api/platform/departments/${A.id}`, { status: 'active' });
    dir = (await api.call('GET', '/dept/')).body;
    ok(dir.departments.some((d) => d.slug === A.slug && d.name === A.name) && Object.keys(dir.departments[0]).join() === 'name,slug',
      L('the launcher list: name and short name of open departments only'));
  } finally {
    for (const id of made) {
      const files = (await api.call('GET', `/api/platform/departments/${id}/files`)).body;
      for (const f of (files && files.files) || []) await api.call('DELETE', `/api/platform/files/${f.id}`);
      await api.call('DELETE', `/api/platform/departments/${id}`);
    }
    if (!isMemory) await db.query(`DELETE FROM departments WHERE slug LIKE $1`, [`test-bot-${tag}%`]).catch(() => {});
    platform.stop();
    api.close();
  }
}

// ── pyservice: the internal key, and a stopped service ───────────────────────
async function pyserviceChecks() {
  let seenKey = null;
  const srv = http.createServer((req, res) => {
    seenKey = req.headers['x-dept-internal'];
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      const b = JSON.parse(body);
      if (b.boom) { res.writeHead(503, { 'content-type': 'application/json' }); return res.end(JSON.stringify({ success: false, error: 'model down' })); }
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ success: true, echo: b.x }));
    });
  });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const call = pyservice.createClient(`http://127.0.0.1:${srv.address().port}`);
  const okRes = await call('/api/dept/encode', { x: 42 });
  const expected = crypto.createHmac('sha256', process.env.JWT_SECRET).update('dept-internal-v1').digest('hex');
  ok(okRes.echo === 42 && seenKey === expected, 'pyservice: the reply comes back, the internal key is sent');
  const err = await call('/x', { boom: true }).catch((e) => e);
  ok(err.status === 503 && err.message === 'model down', 'pyservice: a service error keeps its message');
  srv.close();
  const gone = await pyservice.createClient('http://127.0.0.1:1')('/x', {}).catch((e) => e);
  ok(gone.status === 503 && /not running/.test(gone.message), 'pyservice: a stopped service is a plain 503');
}

(async () => {
  await pyserviceChecks();
  await scenario('stand-in store', memoryStore(), true);
  if (db.haveConfig()) {
    const pg = require(path.join(NODE, 'platform', 'store'));
    await scenario('PostgreSQL store', pg, false);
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
