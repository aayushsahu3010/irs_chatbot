'use strict';

/**
 * The launcher's department assistants (selection/routes/select.js
 * GET /select/departments): the list comes from the bot that hosts the department
 * platform (GET /dept/ on the CHiPS bot's port), each with where to open it.
 *   · behind nginx (X-Pipeline-Base: /pipeline/) → /pipeline/chips/dept/<name>/
 *   · locally → http://<host>:<chips port>/dept/<name>/
 *   · malformed entries are dropped; the bot not running → an empty list
 *
 * Run:  node tests/test_launcher_departments.js
 */

const assert = require('assert');
const http = require('http');
const path = require('path');

const SEL = path.join(__dirname, '..', 'selection');
const express = require(path.join(SEL, 'node_modules', 'express'));
const router = require(path.join(SEL, 'routes', 'select'));
const { PIPELINES } = require(path.join(SEL, 'server', 'utils', 'pipelines'));

const passed = [];
function ok(cond, label) { assert.ok(cond, label); passed.push(label); console.log(`PASS: ${label}`); }

(async () => {
  delete process.env.PIPELINE_PUBLIC_URL;
  const port = PIPELINES.chips.nodePort;
  const bot = http.createServer((req, res) => {
    res.setHeader('content-type', 'application/json');
    if (req.url !== '/dept/') { res.statusCode = 404; return res.end('{}'); }
    res.end(JSON.stringify({ success: true, departments: [
      { name: 'Health and Family Welfare', slug: 'health' },
      { name: 'Bad', slug: '../../etc' },
      { name: 42, slug: 'numbers' },
    ] }));
  });
  try {
    await new Promise((resolve, reject) => { bot.once('error', reject); bot.listen(port, '127.0.0.1', resolve); });
  } catch (err) {
    console.log(`SKIP: port ${port} (the CHiPS bot's) is in use here — ${err.code}`);
    return;
  }
  const app = express();
  app.use('/select', router);
  const srv = app.listen(0);
  await new Promise((r) => srv.once('listening', r));
  const base = `http://127.0.0.1:${srv.address().port}`;

  const proxied = await (await fetch(`${base}/select/departments`, { headers: { 'x-pipeline-base': '/pipeline/' } })).json();
  ok(proxied.departments.length === 1 && proxied.departments[0].url === '/pipeline/chips/dept/health/'
     && proxied.departments[0].name === 'Health and Family Welfare',
  'behind nginx: /pipeline/chips/dept/<name>/; malformed entries dropped');
  const local = await (await fetch(`${base}/select/departments`)).json();
  ok(local.departments[0].url === `http://127.0.0.1:${port}/dept/health/`, 'locally: the CHiPS bot’s own port');

  await new Promise((r) => bot.close(r));
  const none = await (await fetch(`${base}/select/departments`)).json();
  ok(none.success && none.departments.length === 0, 'the CHiPS bot not running: an empty list (no section shown)');
  srv.close();
  console.log(`\nAll ${passed.length} checks passed.`);
})().catch((err) => { console.error('FAIL:', err.message); process.exit(1); });
