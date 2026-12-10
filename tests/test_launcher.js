'use strict';

/**
 * The bot launcher (selection/server/utils/pipelines.js): several launches of the
 * same bot while it is still starting must share ONE start — they used to kill the
 * starting instance's ports and start another, over and over.
 *
 * Fake backends: child_process.spawn is replaced by a stand-in that opens a tiny
 * HTTP server on the bot's port after a delay (like Flask loading its models), and
 * execSync (the port cleanup) by one that finds nothing to kill.
 *
 * Run:  node tests/test_launcher.js
 */

const assert = require('assert');
const cp = require('child_process');
const http = require('http');
const path = require('path');
const { EventEmitter } = require('events');

const passed = [];
function check(cond, label) {
  assert.ok(cond, label);
  passed.push(label);
  console.log(`PASS: ${label}`);
}

const servers = [];
let spawned = 0;
cp.execSync = () => { throw new Error('nothing listening'); };     // port cleanup: no-op
cp.spawn = (_cmd, _args, opts) => {
  spawned += 1;
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killed = false;
  child.kill = () => { child.killed = true; };
  const port = Number(opts.env.FLASK_PORT && opts.env.PORT ? opts.env.PORT : opts.env.FLASK_PORT);
  setTimeout(() => {
    const s = http.createServer((_q, r) => { r.writeHead(200); r.end('{"status":"ok"}'); });
    s.listen(port, '127.0.0.1');
    servers.push(s);
  }, 800);
  return child;
};

const pipes = require(path.join(__dirname, '..', 'selection', 'server', 'utils', 'pipelines'));
const name = Object.keys(pipes.PIPELINES).find((n) => n !== 'finance');

(async () => {
  try {
    const results = await Promise.all([1, 2, 3, 4, 5].map(() => pipes.launchPipeline(name)));
    check(results.every((r) => r.success), `five launches of '${name}' at once all succeed`);
    check(spawned === 2, `... and start it ONCE — one backend + one UI (${spawned} processes started)`);
    const again = await pipes.launchPipeline(name);
    check(again.success && spawned === 2, 'a launch when it is already running starts nothing');
  } finally {
    servers.forEach((s) => s.close());
  }
  console.log(`\nALL ${passed.length} LAUNCHER TESTS PASSED`);
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
