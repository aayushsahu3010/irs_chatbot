'use strict';

/**
 * Department platform, phase 1 (core/05_webui/nodejs/platform/):
 *   · which files may be uploaded, and that a file is what its name says
 *     (an .exe renamed .pdf, a .docx with macros, a .txt that is not text …)
 *   · the upload routes end to end: storage is refused past a department's
 *     allowance (also for two uploads at once), pieces arrive in order, a wrong
 *     file stops at its first piece, the same file twice is refused, deleting frees
 *     the storage, a disabled department takes no files, the files land on disk
 *     under ids — never the uploaded name
 *
 * Run:  node tests/test_platform.js
 *
 * The route scenario runs against an in-memory stand-in for platform/store.js, and
 * AGAIN against the real PostgreSQL store when a database is configured
 * (DATABASE_URL or PG* vars) — throwaway departments named test-platform-*, deleted
 * at the end.
 */

const assert = require('assert');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

const NODE = path.join(__dirname, '..', 'core', '05_webui', 'nodejs');
const express = require(path.join(NODE, 'node_modules', 'express'));
const check = require(path.join(NODE, 'platform', 'filecheck'));
const { createPlatform, slugify, CHUNK_BYTES } = require(path.join(NODE, 'platform', 'routes'));
const db = require(path.join(NODE, 'gad', 'db'));

const passed = [];
function ok(cond, label) {
  assert.ok(cond, label);
  passed.push(label);
  console.log(`PASS: ${label}`);
}

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'platform-'));
const tmpFile = (name, bytes) => { const p = path.join(TMP, name); fs.writeFileSync(p, bytes); return p; };

// ── tiny file builders ────────────────────────────────────────────────────────
function zip(names) {          // stored entries, enough for the central-directory reader
  const locals = []; const central = []; let offset = 0;
  for (const name of names) {
    const n = Buffer.from(name); const data = Buffer.from('x');
    const lh = Buffer.alloc(30); lh.writeUInt32LE(0x04034b50, 0); lh.writeUInt16LE(n.length, 26);
    lh.writeUInt32LE(1, 18); lh.writeUInt32LE(1, 22);
    locals.push(lh, n, data);
    const ch = Buffer.alloc(46); ch.writeUInt32LE(0x02014b50, 0);
    ch.writeUInt32LE(1, 20); ch.writeUInt32LE(name.endsWith('huge.xml') ? 0x7ffffff0 : 1, 24);
    ch.writeUInt16LE(n.length, 28); ch.writeUInt32LE(offset, 42);
    central.push(ch, n);
    offset += 30 + n.length + 1;
  }
  const cd = Buffer.concat(central);
  const eocd = Buffer.alloc(22); eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(names.length, 8); eocd.writeUInt16LE(names.length, 10);
  eocd.writeUInt32LE(cd.length, 12); eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cd, eocd]);
}
const OLE = Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]);
const ole = (...streams) => Buffer.concat([OLE, Buffer.alloc(504), ...streams.map((s) => Buffer.from(s, 'utf16le')), Buffer.alloc(512)]);
const pdf = (extra = 1000) => Buffer.concat([Buffer.from('%PDF-1.7\n'), crypto.randomBytes(extra), Buffer.from('\n%%EOF\n')]);

async function main() {
  // ── 1. types and names (pure) ───────────────────────────────────────────────
  ok(check.kindOf('Circular.PDF') === 'pdf' && check.kindOf('a.jpeg') === 'jpg' && check.kindOf('scan.TIFF') === 'tif',
    'kindOf: extension decides the kind, any case');
  ok(['setup.exe', 'x.bat', 'macro.docm', 'a.js', 'noext', 'a.pdf.exe', ''].every((n) => check.kindOf(n) === null),
    'kindOf: programs, macro documents and unknown types are refused');
  ok(check.cleanName('..\\..\\etc/passwd.pdf') === 'passwd.pdf', 'cleanName: no folders survive');
  ok(check.cleanName('a<script>b.pdf') === 'ascriptb.pdf' && check.cleanName('\u0000.hidden.txt') === 'hidden.txt',
    'cleanName: markup, control characters and leading dots go');
  ok(check.cleanName('अर्जित अवकाश नियम.pdf') === 'अर्जित अवकाश नियम.pdf', 'cleanName: Hindi names are kept');
  ok(check.cleanName('x'.repeat(300) + '.docx').length === 200 && check.cleanName('x'.repeat(300) + '.docx').endsWith('.docx'),
    'cleanName: long names are cut, keeping the extension');
  process.env.PLATFORM_FILE_TYPES = 'pdf,txt';
  ok(check.kindOf('a.docx') === null && check.kindOf('a.pdf') === 'pdf' && check.describe().length === 2,
    'PLATFORM_FILE_TYPES narrows the allowed kinds');
  delete process.env.PLATFORM_FILE_TYPES;
  ok(slugify('Health & Family Welfare') === 'health-family-welfare' && slugify('स्वास्थ्य विभाग') === '',
    'slugify: English words to a short name; Hindi alone gives none');

  // ── 2. headers ──────────────────────────────────────────────────────────────
  ok(check.checkHeader(pdf(), 'pdf') === null, 'header: a PDF is a PDF');
  ok(/program/.test(check.checkHeader(Buffer.concat([Buffer.from('MZ'), Buffer.alloc(200)]), 'pdf')),
    'header: a Windows program renamed .pdf is refused as a program');
  ok(/program/.test(check.checkHeader(Buffer.from([0x7f, 0x45, 0x4c, 0x46, 2, 1, 1]), 'txt')),
    'header: a Linux program renamed .txt is refused');
  ok(/not a real/.test(check.checkHeader(Buffer.from('hello'), 'docx')), 'header: text renamed .docx is refused');
  ok(check.checkHeader(zip(['a']), 'pptx') === null && check.checkHeader(OLE, 'doc') === null,
    'header: zip for .docx/.pptx, the 97-2003 container for .doc/.ppt');
  ok(check.checkHeader(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), 'png') === null
     && check.checkHeader(Buffer.from([0xff, 0xd8, 0xff, 0xe0]), 'jpg') === null
     && check.checkHeader(Buffer.from([0x49, 0x49, 0x2a, 0x00]), 'tif') === null
     && /not a real/.test(check.checkHeader(Buffer.from([0xff, 0xd8, 0xff, 0xe0]), 'png')),
  'header: image signatures');
  ok(/empty/.test(check.checkHeader(Buffer.alloc(0), 'pdf')), 'header: an empty file is refused');

  // ── 3. whole files ──────────────────────────────────────────────────────────
  const docx = ['[Content_Types].xml', '_rels/.rels', 'word/document.xml'];
  ok(await check.checkFile(tmpFile('ok.docx', zip(docx)), 'docx') === null, 'file: a real .docx is accepted');
  ok(/not a real Word/.test(await check.checkFile(tmpFile('xlsx.docx', zip(['[Content_Types].xml', 'xl/workbook.xml'])), 'docx')),
    'file: an Excel file renamed .docx is refused');
  ok(/macros/.test(await check.checkFile(tmpFile('m.docx', zip([...docx, 'word/vbaProject.bin'])), 'docx')),
    'file: a .docx holding macros is refused');
  ok(/1 GB/.test(await check.checkFile(tmpFile('bomb.docx', zip([...docx, 'a/huge.xml', 'b/huge.xml', 'c/huge.xml'])), 'docx')),
    'file: a .docx unpacking past 1 GB is refused');
  ok(/damaged/.test(await check.checkFile(tmpFile('cut.pptx', zip(['[Content_Types].xml', 'ppt/presentation.xml']).subarray(0, 60)), 'pptx')),
    'file: a cut-off .pptx is refused as damaged');
  ok(await check.checkFile(tmpFile('ok.pptx', zip(['[Content_Types].xml', 'ppt/presentation.xml'])), 'pptx') === null,
    'file: a real .pptx is accepted');
  ok(await check.checkFile(tmpFile('ok.doc', ole('WordDocument', '1Table')), 'doc') === null, 'file: a real .doc is accepted');
  ok(/not a real Word/.test(await check.checkFile(tmpFile('xls.doc', ole('Workbook')), 'doc')),
    'file: a 97-2003 Excel file renamed .doc is refused');
  ok(/macros/.test(await check.checkFile(tmpFile('m.doc', ole('WordDocument', '_VBA_PROJECT')), 'doc')),
    'file: a .doc holding macros is refused');
  ok(await check.checkFile(tmpFile('ok.ppt', ole('PowerPoint Document')), 'ppt') === null, 'file: a real .ppt is accepted');
  // UTF-8 Hindi text over 1 MB, so a character straddles the reader's piece boundary
  const hindi = Buffer.from('अर्जित अवकाश के नियम। '.repeat(40000));
  ok(hindi.length > 1024 * 1024 && await check.checkFile(tmpFile('ok.txt', hindi), 'txt') === null,
    'file: long UTF-8 Hindi text is accepted (characters across read boundaries)');
  ok(/UTF-8/.test(await check.checkFile(tmpFile('latin.txt', Buffer.from([0x63, 0x61, 0x66, 0xe9, 0x20, 0x61])), 'txt')),
    'file: non-UTF-8 text is refused with how to fix it');
  ok(/not a text file/.test(await check.checkFile(tmpFile('u16.txt', Buffer.from('﻿hello', 'utf16le')), 'txt')),
    'file: UTF-16 text (NUL bytes) is refused as not plain text');

  // ── 4. the routes, end to end ───────────────────────────────────────────────
  await scenario('stand-in store', memoryStore(), true);
  if (db.haveConfig()) {
    const pgStore = require(path.join(NODE, 'platform', 'store'));
    await scenario('PostgreSQL store', pgStore, false);
    await db.close();
  } else {
    console.log('SKIP: PostgreSQL store (no DATABASE_URL / PG* vars) — the same scenario ran on the stand-in only');
  }

  // ── 5. off on other bots, and without a database ────────────────────────────
  {
    const other = await serve(createPlatform({ store: memoryStore(), root: TMP, enabled: false, haveDatabase: () => true }));
    const s = await other.call('GET', '/status');
    const d = await other.call('GET', '/departments');
    ok(s.body.enabled === false && d.status === 404, 'another bot: status says not enabled, the rest is 404');
    other.close();
    const nodb = createPlatform({ store: memoryStore(), root: TMP, enabled: true, haveDatabase: () => false });
    await nodb.init();
    const n = await serve(nodb);
    const r = await n.call('GET', '/departments');
    ok(r.status === 503 && /PostgreSQL/.test(r.body.error), 'no database: 503 saying PostgreSQL is needed');
    n.close();
  }

  fs.rmSync(TMP, { recursive: true, force: true });
  console.log(`\nAll ${passed.length} checks passed.`);
}

if (require.main === module) {
  main().catch((err) => {
    console.error('FAIL:', err.message);
    console.error(err.stack);
    process.exit(1);
  });
}
module.exports = { memoryStore };   // also used by a local page preview

// ── helpers ──────────────────────────────────────────────────────────────────
async function serve(platform) {
  const app = express();
  app.use((req, _res, next) => { req.gadUser = { username: 'tester', role: 'admin' }; next(); });
  app.use('/api/platform', platform.router);
  const srv = app.listen(0);
  await new Promise((r) => srv.once('listening', r));
  const base = `http://127.0.0.1:${srv.address().port}/api/platform`;
  return {
    async call(method, p, body, { plain = false } = {}) {
      const opts = { method, headers: {} };
      if (body !== undefined) {
        opts.headers['content-type'] = 'application/json';
        opts.body = JSON.stringify(plain ? body : { b64: Buffer.from(JSON.stringify(body)).toString('base64') });
      }
      const res = await fetch(base + p, opts);
      const type = res.headers.get('content-type') || '';
      const out = { status: res.status, headers: res.headers };
      if (type.includes('json')) out.body = await res.json();
      else out.bytes = Buffer.from(await res.arrayBuffer());
      return out;
    },
    close: () => srv.close(),
  };
}

async function upload(api, deptId, name, bytes) {
  const start = await api.call('POST', `/departments/${deptId}/files`, { name, size: bytes.length });
  if (start.status !== 201) return start;
  const id = start.body.file.id;
  for (let off = 0; off < bytes.length; off += CHUNK_BYTES) {
    const r = await api.call('PUT', `/files/${id}/chunk`,
      { offset: off, data: bytes.subarray(off, off + CHUNK_BYTES).toString('base64') }, { plain: true });
    if (r.status !== 200) return r;
  }
  return api.call('POST', `/files/${id}/finish`);
}

async function scenario(label, store, isMemory) {
  const root = fs.mkdtempSync(path.join(TMP, 'root-'));
  const platform = createPlatform({ store, root, enabled: true, haveDatabase: () => true });
  await platform.init();
  const api = await serve(platform);
  const tag = crypto.randomBytes(3).toString('hex');
  const MB = 1024 * 1024;
  const made = [];
  try {
    const st = await api.call('GET', '/status');
    ok(st.body.enabled && st.body.ready && st.body.types.length === 9 && st.body.chunkBytes === CHUNK_BYTES,
      `[${label}] status: ready, nine file kinds, piece size`);

    const c = await api.call('POST', '/departments', { name: `Test Platform ${tag} Health`, quotaBytes: 10 * MB });
    ok(c.status === 201 && c.body.department.slug === `test-platform-${tag}-health` && c.body.department.quotaBytes === 10 * MB
       && c.body.department.usedBytes === 0 && c.body.department.createdBy === 'tester',
    `[${label}] create: name + storage; short name made from the name`);
    const dept = c.body.department; made.push(dept.id);

    const dupName = await api.call('POST', '/departments', { name: `test platform ${tag} HEALTH`, slug: `test-platform-${tag}-x`, quotaBytes: MB });
    const dupSlug = await api.call('POST', '/departments', { name: `Test Platform ${tag} Other`, slug: dept.slug, quotaBytes: MB });
    ok(dupName.status === 409 && /name/.test(dupName.body.error) && dupSlug.status === 409 && /short name/.test(dupSlug.body.error),
      `[${label}] create: the same name (any case) or short name twice is refused`);
    const reserved = await api.call('POST', '/departments', { name: 'Chips', slug: 'chips', quotaBytes: MB });
    const hindiOnly = await api.call('POST', '/departments', { name: 'स्वास्थ्य विभाग', quotaBytes: MB });
    const noSize = await api.call('POST', '/departments', { name: `Test Platform ${tag} Y`, quotaBytes: 0 });
    ok(reserved.status === 400 && hindiOnly.status === 400 && /English/.test(hindiOnly.body.error) && noSize.status === 400,
      `[${label}] create: a bot's name, no English short name, or no storage is refused`);
    const plain = await api.call('POST', '/departments', { name: `Test Platform ${tag} Plain`, quotaBytes: MB }, { plain: true });
    ok(plain.status === 201, `[${label}] create: a plain JSON body works too`);
    made.push(plain.body.department.id);

    // upload over two pieces
    const big = pdf(CHUNK_BYTES + 300 * 1024);
    const up = await upload(api, dept.id, 'नियम/../Leave Rules.pdf', big);
    ok(up.status === 200 && up.body.file.status === 'uploaded' && up.body.file.name === 'Leave Rules.pdf'
       && up.body.file.sizeBytes === big.length
       && up.body.file.sha256 === crypto.createHash('sha256').update(big).digest('hex')
       && up.body.file.processing === 'not_started',
    `[${label}] upload: a ${(big.length / MB).toFixed(1)} MB PDF in two pieces, stored and not processed`);
    const onDisk = path.join(root, 'platform', 'departments', String(dept.id), 'files', `${up.body.file.id}.pdf`);
    ok(fs.existsSync(onDisk) && fs.readFileSync(onDisk).equals(big)
       && !fs.readdirSync(path.join(root, 'platform', 'departments', String(dept.id), 'incoming')).length,
    `[${label}] upload: the file is on disk under its id, nothing left in incoming/`);

    const dl = await api.call('GET', `/files/${up.body.file.id}/download`);
    ok(dl.status === 200 && dl.bytes.equals(big) && /attachment/.test(dl.headers.get('content-disposition'))
       && dl.headers.get('content-type') === 'application/pdf',
    `[${label}] download: the same bytes, as an attachment`);

    const again = await upload(api, dept.id, 'copy.pdf', big);
    ok(again.status === 409 && /already uploaded as “Leave Rules.pdf”/.test(again.body.error),
      `[${label}] upload: the same file twice is refused, naming the first`);

    let d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(d.department.usedBytes === big.length && d.department.fileCount === 1 && d.files.length === 1,
      `[${label}] storage: counts the stored file only (the refused copy freed its space)`);

    // storage limit
    const tooBig = await api.call('POST', `/departments/${dept.id}/files`, { name: 'huge.pdf', size: 10 * MB - big.length + 1 });
    ok(tooBig.status === 413 && tooBig.body.freeBytes === 10 * MB - big.length,
      `[${label}] storage: a file one byte past the free space is refused, saying what is free`);
    const free = 10 * MB - big.length;
    const [a, b] = await Promise.all([
      api.call('POST', `/departments/${dept.id}/files`, { name: 'a.pdf', size: Math.floor(free * 0.6) }),
      api.call('POST', `/departments/${dept.id}/files`, { name: 'b.pdf', size: Math.floor(free * 0.6) }),
    ]);
    ok([a.status, b.status].sort().join(',') === '201,413',
      `[${label}] storage: two uploads at once cannot both take the last free space`);
    const held = a.status === 201 ? a : b;
    d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(d.department.usedBytes === big.length + Math.floor(free * 0.6),
      `[${label}] storage: an upload in progress holds its space`);
    await api.call('DELETE', `/files/${held.body.file.id}`);
    d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(d.department.usedBytes === big.length && d.files.length === 1, `[${label}] storage: a cancelled upload frees its space`);

    // pieces out of order, wrong contents, incomplete
    const s1 = await api.call('POST', `/departments/${dept.id}/files`, { name: 'notes.txt', size: 10 });
    const skip = await api.call('PUT', `/files/${s1.body.file.id}/chunk`, { offset: 5, data: Buffer.from('world').toString('base64') }, { plain: true });
    ok(skip.status === 409 && skip.body.received === 0, `[${label}] pieces: one out of order is answered with where to carry on`);
    await api.call('PUT', `/files/${s1.body.file.id}/chunk`, { offset: 0, data: Buffer.from('hello').toString('base64') }, { plain: true });
    const early = await api.call('POST', `/files/${s1.body.file.id}/finish`);
    ok(early.status === 409 && early.body.received === 5, `[${label}] finish: an incomplete upload is not kept`);
    const over = await api.call('PUT', `/files/${s1.body.file.id}/chunk`, { offset: 5, data: Buffer.from('world!!').toString('base64') }, { plain: true });
    ok(over.status === 400, `[${label}] pieces: more bytes than the declared size are refused`);
    const junk = await api.call('PUT', `/files/${s1.body.file.id}/chunk`, { offset: 5, data: '<b>not base64</b>' }, { plain: true });
    ok(junk.status === 400, `[${label}] pieces: data that is not base64 is refused`);
    await api.call('PUT', `/files/${s1.body.file.id}/chunk`, { offset: 5, data: Buffer.from('world').toString('base64') }, { plain: true });
    const fin = await api.call('POST', `/files/${s1.body.file.id}/finish`);
    const fin2 = await api.call('POST', `/files/${s1.body.file.id}/finish`);
    ok(fin.status === 200 && fin.body.file.kind === 'txt' && fin2.status === 200, `[${label}] finish: a text file, and finishing twice is harmless`);

    const exe = Buffer.concat([Buffer.from('MZ'), crypto.randomBytes(5000)]);
    const disguised = await upload(api, dept.id, 'report.pdf', exe);
    d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(disguised.status === 400 && /program/.test(disguised.body.error) && d.files.length === 2,
      `[${label}] upload: a program named report.pdf stops at its first piece and holds no space`);
    const macro = await upload(api, dept.id, 'm.docx', zip([...['[Content_Types].xml', 'word/document.xml'], 'word/vbaProject.bin']));
    ok(macro.status === 400 && /macros/.test(macro.body.error), `[${label}] upload: a .docx with macros is refused at the end`);
    const exeName = await api.call('POST', `/departments/${dept.id}/files`, { name: 'setup.exe', size: 100 });
    ok(exeName.status === 400 && /Allowed:/.test(exeName.body.error), `[${label}] upload: an .exe name is refused before anything is sent`);
    const huge = await api.call('POST', `/departments/${dept.id}/files`, { name: 'x.pdf', size: 201 * MB });
    ok(huge.status === 413, `[${label}] upload: a file over the per-file limit is refused`);

    // storage changes, disabling
    const shrink = await api.call('PATCH', `/departments/${dept.id}`, { quotaBytes: MB });
    ok(shrink.status === 409 && shrink.body.usedBytes === big.length + 10,
      `[${label}] storage: cannot go below what is used (says how much)`);
    const grow = await api.call('PATCH', `/departments/${dept.id}`, { quotaBytes: 20 * MB });
    ok(grow.status === 200 && grow.body.department.quotaBytes === 20 * MB, `[${label}] storage: can be raised`);
    await api.call('PATCH', `/departments/${dept.id}`, { status: 'disabled' });
    const blocked = await api.call('POST', `/departments/${dept.id}/files`, { name: 'n.pdf', size: 100 });
    ok(blocked.status === 409 && /disabled/.test(blocked.body.error), `[${label}] disabled: no files can be added`);
    await api.call('PATCH', `/departments/${dept.id}`, { status: 'active' });

    // stale uploads are cleared
    const stale = await api.call('POST', `/departments/${dept.id}/files`, { name: 'stale.pdf', size: 1000 });
    await api.call('PUT', `/files/${stale.body.file.id}/chunk`, { offset: 0, data: pdf(10).toString('base64') }, { plain: true });
    if (isMemory) store._age(stale.body.file.id, 25);
    else await db.query(`UPDATE department_files SET created_at = now() - interval '25 hours' WHERE id = $1`, [stale.body.file.id]);
    await platform.cleanup();
    d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(!d.files.some((f) => f.id === stale.body.file.id)
       && !fs.readdirSync(path.join(root, 'platform', 'departments', String(dept.id), 'incoming')).length,
    `[${label}] cleanup: an upload left for over a day is cleared, with its piece`);

    // deleting
    const busy = await api.call('DELETE', `/departments/${dept.id}`);
    ok(busy.status === 409, `[${label}] delete: a department with files is kept`);
    for (const f of d.files) await api.call('DELETE', `/files/${f.id}`);
    d = (await api.call('GET', `/departments/${dept.id}/files`)).body;
    ok(d.department.usedBytes === 0 && d.files.length === 0 && !fs.existsSync(onDisk),
      `[${label}] delete file: storage freed, bytes removed from disk`);
    const gone = await api.call('GET', `/files/${up.body.file.id}/download`);
    ok(gone.status === 404, `[${label}] delete file: it can no longer be downloaded`);
    const del = await api.call('DELETE', `/departments/${dept.id}`);
    ok(del.status === 200 && !fs.existsSync(path.join(root, 'platform', 'departments', String(dept.id))),
      `[${label}] delete: an empty department goes, with its folder`);
    made.splice(made.indexOf(dept.id), 1);
    const bad = await api.call('GET', '/files/not-an-id/download');
    ok(bad.status === 400, `[${label}] ids are checked before use`);
  } finally {
    for (const id of made) await api.call('DELETE', `/departments/${id}`).catch(() => {});
    if (!isMemory) await db.query(`DELETE FROM department_files WHERE department_id IN (SELECT id FROM departments WHERE slug LIKE $1)`, [`test-platform-${tag}%`]).catch(() => {});
    if (!isMemory) await db.query(`DELETE FROM departments WHERE slug LIKE $1`, [`test-platform-${tag}%`]).catch(() => {});
    platform.stop();
    api.close();
  }
}

/** In-memory stand-in with platform/store.js's functions and behaviour. */
function memoryStore() {
  const depts = new Map(); const files = new Map(); let nextId = 1;
  const users = new Map(); let nextUser = 1;
  const chunks = []; let nextChunk = 1; const queries = [];
  const live = (f) => f && f.status === 'uploaded' && f.processing === 'done';
  const cos = (a, b) => {
    let d = 0; let na = 0; let nb = 0;
    for (let i = 0; i < a.length; i++) { d += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; }
    return na && nb ? d / Math.sqrt(na * nb) : 0;
  };
  const chunkView = (c, score) => ({ id: c.id, fileId: c.fileId, seq: c.seq, pageFrom: c.page_from ?? null,
    pageTo: c.page_to ?? null, text: c.text, contextLine: c.context_line ?? null, section: c.section ?? null,
    sparse: c.sparse || {}, fileName: files.get(c.fileId).name, score });
  const failure = (status, message, extra) => Object.assign(new Error(message), { status }, extra || {});
  const used = (id) => [...files.values()].filter((f) => f.departmentId === id && f.status !== 'deleted')
    .reduce((s, f) => s + f.sizeBytes, 0);
  const view = (d) => ({ ...d, usedBytes: used(d.id),
    fileCount: [...files.values()].filter((f) => f.departmentId === d.id && f.status === 'uploaded').length,
    readyCount: [...files.values()].filter((f) => f.departmentId === d.id && live(f)).length,
    userCount: [...users.values()].filter((u) => u.departmentId === d.id).length });
  const pub = ({ passwordHash, ...u }) => ({ ...u });
  const findUser = (departmentId, userId) => {
    const u = users.get(userId);
    if (!u || u.departmentId !== departmentId) throw failure(404, 'Account not found.');
    return u;
  };
  const guard = (departmentId, target, after, actor) => {
    if (!actor) return;
    const stillAdmin = after.status === 'active' && after.role === 'admin';
    if (target.id === actor && !stillAdmin) throw failure(409, 'You cannot block, delete or demote your own account.');
    if (target.status === 'active' && target.role === 'admin' && !stillAdmin
        && ![...users.values()].some((u) => u.departmentId === departmentId && u.id !== target.id && u.role === 'admin' && u.status === 'active')) {
      throw failure(409, 'The department needs at least one active admin account.');
    }
  };
  const get = (id) => { const d = depts.get(id); if (!d) throw failure(404, 'Department not found.'); return d; };
  const unique = (name, slug, self) => {
    for (const d of depts.values()) {
      if (d.id === self) continue;
      if (slug && d.slug === slug) throw failure(409, 'Another department already has that short name.');
      if (name && d.name.toLowerCase() === name.toLowerCase()) throw failure(409, 'A department with that name already exists.');
    }
  };
  return {
    async init() {},
    async listDepartments() { return [...depts.values()].map(view); },
    async getDepartment(id) { return view(get(id)); },
    async getDepartmentBySlug(slug) {
      const d = [...depts.values()].find((x) => x.slug === slug);
      if (!d) throw failure(404, 'Department not found.');
      return view(d);
    },
    async createDepartment({ name, slug, quotaBytes, by }) {
      unique(name, slug);
      const d = { id: nextId++, slug, name, quotaBytes, status: 'active', listed: false, createdBy: by, createdAt: new Date().toISOString() };
      depts.set(d.id, d); return view(d);
    },
    async updateDepartment(id, { name, quotaBytes, status, listed }) {
      const d = get(id);
      if (quotaBytes !== undefined && quotaBytes < used(id)) throw failure(409, 'The department already uses more than that.', { usedBytes: used(id) });
      if (name !== undefined) unique(name, null, id);
      Object.assign(d, name !== undefined ? { name } : {}, quotaBytes !== undefined ? { quotaBytes } : {},
        status !== undefined ? { status } : {}, listed !== undefined ? { listed } : {});
      return view(d);
    },
    async deleteDepartment(id) {
      get(id);
      if (used(id) > 0) throw failure(409, 'Delete the department’s files first.');
      for (const [k, f] of files) if (f.departmentId === id) files.delete(k);
      for (const [k, u] of users) if (u.departmentId === id) users.delete(k);
      depts.delete(id);
    },
    async listFiles(id) { return [...files.values()].filter((f) => f.departmentId === id && f.status !== 'deleted').reverse(); },
    async getFile(id) { const f = files.get(id); if (!f || f.status === 'deleted') throw failure(404, 'File not found.'); return { ...f }; },
    async reserveFile(departmentId, { id, name, kind, sizeBytes, by }) {
      const d = get(departmentId);
      if (d.status !== 'active') throw failure(409, 'This department is disabled; files cannot be added.');
      const free = d.quotaBytes - used(departmentId);
      if (sizeBytes > free) throw failure(413, 'Not enough storage left for this file.', { freeBytes: Math.max(0, free) });
      const f = { id, departmentId, name, kind, sizeBytes, sha256: null, status: 'uploading', scan: 'not_scanned',
        processing: 'not_started', processingError: null, processedAt: null, chunkCount: 0, pageCount: null,
        uploadedBy: by, createdAt: new Date(), uploadedAt: null };
      files.set(id, f); return { ...f };
    },
    async markUploaded(id, { sha256, scan }) {
      const f = files.get(id);
      if (!f || f.status !== 'uploading') throw failure(409, 'This upload is no longer open.');
      const same = [...files.values()].find((g) => g.departmentId === f.departmentId && g.status === 'uploaded' && g.sha256 === sha256);
      if (same) throw failure(409, `The same file is already uploaded as “${same.name}”.`);
      Object.assign(f, { status: 'uploaded', sha256, scan, uploadedAt: new Date() }); return { ...f };
    },
    async dropUpload(id) { const f = files.get(id); if (f && f.status === 'uploading') files.delete(id); },
    async markDeleted(id) {
      const f = files.get(id);
      if (!f || f.status !== 'uploaded') throw failure(404, 'File not found.');
      f.status = 'deleted'; f.chunkCount = 0;
      for (let i = chunks.length - 1; i >= 0; i--) if (chunks[i].fileId === id) chunks.splice(i, 1);
      return { ...f };
    },
    async staleUploads(hours) {
      const cutoff = Date.now() - hours * 3600 * 1000;
      return [...files.values()].filter((f) => f.status === 'uploading' && f.createdAt.getTime() < cutoff).map((f) => ({ ...f }));
    },
    _age(id, hours) { files.get(id).createdAt = new Date(Date.now() - hours * 3600 * 1000); },
    async listUsers(departmentId) {
      return [...users.values()].filter((u) => u.departmentId === departmentId)
        .sort((a, b) => a.role.localeCompare(b.role) || a.username.localeCompare(b.username)).map(pub);
    },
    async getUser(departmentId, userId) { return pub(findUser(departmentId, userId)); },
    async getLogin(departmentId, username) {
      const u = [...users.values()].find((x) => x.departmentId === departmentId && x.username === username);
      return u ? { ...u } : null;
    },
    async createUser(departmentId, { username, role, passwordHash, by }) {
      get(departmentId);
      if ([...users.values()].some((u) => u.departmentId === departmentId && u.username === username)) {
        throw failure(409, 'That username is already taken in this department.');
      }
      const u = { id: nextUser++, departmentId, username, role, status: 'active', sessionEpoch: 0, passwordHash,
        createdBy: by, createdAt: new Date().toISOString(), lastLoginAt: null };
      users.set(u.id, u); return pub(u);
    },
    async updateUser(departmentId, userId, { role, status, passwordHash }, { actor } = {}) {
      get(departmentId);
      const t = findUser(departmentId, userId);
      const after = { role: role || t.role, status: status || t.status };
      guard(departmentId, t, after, actor);
      const end = !!passwordHash || (after.status === 'blocked' && t.status !== 'blocked');
      Object.assign(t, after, passwordHash ? { passwordHash } : {}, { sessionEpoch: t.sessionEpoch + (end ? 1 : 0) });
      return pub(t);
    },
    async deleteUser(departmentId, userId, { actor } = {}) {
      get(departmentId);
      const t = findUser(departmentId, userId);
      guard(departmentId, t, { role: 'user', status: 'blocked' }, actor);
      users.delete(userId);
    },
    async touchLogin(userId) { const u = users.get(userId); if (u) u.lastLoginAt = new Date().toISOString(); },
    vectors() { return { ready: true, error: null }; },
    async queueFiles(departmentId, fileIds) {
      let n = 0;
      for (const f of files.values()) {
        if (f.departmentId !== departmentId || f.status !== 'uploaded') continue;
        const pick = fileIds ? fileIds.includes(f.id) && !['queued', 'processing'].includes(f.processing)
          : f.processing === 'not_started';
        if (pick) { f.processing = 'queued'; f.processingError = null; f.queuedAt = Date.now() + n; n++; }
      }
      return n;
    },
    async claimNext() {
      const f = [...files.values()].filter((x) => x.processing === 'queued' && x.status === 'uploaded')
        .sort((a, b) => a.uploadedAt - b.uploadedAt || a.queuedAt - b.queuedAt)[0];
      if (!f) return null;
      f.processing = 'processing'; return { ...f };
    },
    async requeueInterrupted() {
      let n = 0;
      for (const f of files.values()) if (f.processing === 'processing') { f.processing = 'queued'; n++; }
      return n;
    },
    async setOutcome(fileId, state, reason) {
      const f = files.get(fileId);
      Object.assign(f, { processing: state, processingError: reason || null, processedAt: new Date(), chunkCount: 0 });
      for (let i = chunks.length - 1; i >= 0; i--) if (chunks[i].fileId === fileId) chunks.splice(i, 1);
    },
    async saveChunks(fileId, list, pageCount) {
      const f = files.get(fileId);
      if (!f || f.status !== 'uploaded' || f.processing !== 'processing') return false;
      for (let i = chunks.length - 1; i >= 0; i--) if (chunks[i].fileId === fileId) chunks.splice(i, 1);
      for (const c of list) chunks.push({ ...c, id: nextChunk++, fileId, departmentId: f.departmentId });
      Object.assign(f, { processing: 'done', processingError: null, processedAt: new Date(), chunkCount: list.length,
        pageCount: pageCount || null });
      return true;
    },
    async searchDense(departmentId, dense, limit) {
      return chunks.filter((c) => c.departmentId === departmentId && live(files.get(c.fileId)))
        .map((c) => chunkView(c, cos(c.dense, dense))).sort((a, b) => b.score - a.score).slice(0, limit);
    },
    async searchExact(departmentId, terms, limit) {
      if (!terms.length) return [];
      return chunks.filter((c) => c.departmentId === departmentId && live(files.get(c.fileId))
        && terms.some((t) => c.text.toLowerCase().includes(t.toLowerCase())))
        .map((c) => chunkView(c, null)).slice(0, limit);
    },
    async countChunks(departmentId) {
      return chunks.filter((c) => c.departmentId === departmentId && live(files.get(c.fileId))).length;
    },
    async logQuery(q) { queries.push({ ...q }); },
    async openDepartments() {
      return [...depts.values()].map(view).filter((d) => d.status === 'active' && d.listed);
    },
    _queries: queries,
    _chunks: chunks,
  };
}
