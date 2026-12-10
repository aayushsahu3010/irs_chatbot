'use strict';

/**
 * deploy/setup-postgres.sh — the parts that run without root or a package manager:
 *   · an existing DATABASE_URL for the same user + database keeps its password
 *     (a re-run must not change the password under running bots)
 *   · DATABASE_URL is set in .env without touching the other lines, replacing an
 *     old value once, appending when absent; others lose read access
 *   · the URL reaches the account-copy step on stdin, not on a command line
 *
 * Run:  node tests/test_setup_postgres.js      (needs bash: Linux, macOS, Git Bash)
 */

const assert = require('assert');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SCRIPT = path.join(__dirname, '..', 'deploy', 'setup-postgres.sh').replace(/\\/g, '/');
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'pg-setup-'));
const passed = [];
function ok(cond, label) { assert.ok(cond, label); passed.push(label); console.log(`PASS: ${label}`); }

function sh(code, input) {
  return execFileSync('bash', ['-c', `source "${SCRIPT}"; ${code}`], { encoding: 'utf8', input }).trim();
}
const posix = (p) => p.replace(/\\/g, '/');
function envFile(name, text) {
  const p = path.join(TMP, name);
  if (text !== null) fs.writeFileSync(p, text);
  return posix(p);
}

// sourcing must not run the installer
ok(sh('echo sourced') === 'sourced', 'sourcing the script runs nothing (main only when executed)');

// names
ok(sh('valid_name gad && valid_name dept_rag && echo y') === 'y', 'valid_name: plain lower-case names');
ok(sh('valid_name "Gad" || valid_name "gad;drop" || valid_name "1gad" || echo n') === 'n', 'valid_name: refuses capitals, SQL, leading digit');

// existing password
const e1 = envFile('a.env', 'FOO=1\nDATABASE_URL=postgres://gad:Abc123xyz@127.0.0.1:5432/gad\nBAR=2\n');
ok(sh(`existing_password "${e1}" gad gad`) === 'Abc123xyz', 'existing_password: same user + database → its password');
ok(sh(`existing_password "${e1}" other gad || echo none`) === 'none', 'existing_password: another user → none');
ok(sh(`existing_password "${e1}" gad otherdb || echo none`) === 'none', 'existing_password: another database → none');
const e2 = envFile('b.env', 'DATABASE_URL="postgresql://gad:Q1w2e3@localhost/gad"\n');
ok(sh(`existing_password "${e2}" gad gad`) === 'Q1w2e3', 'existing_password: quoted, postgresql://, localhost, no port');
const e3 = envFile('c.env', 'DATABASE_URL=postgres://gad:pw@db.example.com:5432/gad\n');
ok(sh(`existing_password "${e3}" gad gad || echo none`) === 'none', 'existing_password: a remote server is not reused');
const e4 = envFile('d.env', '# DATABASE_URL=postgres://gad:old@127.0.0.1:5432/gad\n');
ok(sh(`existing_password "${e4}" gad gad || echo none`) === 'none', 'existing_password: a commented-out line does not count');
ok(sh(`existing_password "${posix(path.join(TMP, 'missing.env'))}" gad gad || echo none`) === 'none', 'existing_password: no .env → none');

// set_env_var
const s1 = envFile('s1.env', 'A=1\nDATABASE_URL=postgres://old\nB=2 # keep\nDATABASE_URL=postgres://older\n');
sh(`set_env_var "${s1}" DATABASE_URL "postgres://gad:New9@127.0.0.1:5432/gad"`);
ok(fs.readFileSync(s1, 'utf8') === 'A=1\nDATABASE_URL=postgres://gad:New9@127.0.0.1:5432/gad\nB=2 # keep\n',
  'set_env_var: replaces the old value once (duplicates dropped), other lines untouched');
const s2 = envFile('s2.env', 'A=1\n# DATABASE_URL=commented\n');
sh(`set_env_var "${s2}" DATABASE_URL "postgres://x"`);
ok(fs.readFileSync(s2, 'utf8') === 'A=1\n# DATABASE_URL=commented\nDATABASE_URL=postgres://x\n',
  'set_env_var: appends when absent; comments stay comments');
const s3 = envFile('s3.env', null);
sh(`set_env_var "${s3}" DATABASE_URL "postgres://y"`);
ok(fs.readFileSync(s3, 'utf8') === 'DATABASE_URL=postgres://y\n', 'set_env_var: creates the file when missing');
if (process.platform !== 'win32') {
  fs.chmodSync(s1, 0o644);
  sh(`set_env_var "${s1}" DATABASE_URL "postgres://z"`);
  ok((fs.statSync(s1).mode & 0o007) === 0, 'set_env_var: others lose read access to .env');
}

// stdin hand-over, as the account-copy step does (minus sudo)
const url = 'postgres://gad:S3cr3tValue@127.0.0.1:5432/gad';
const got = execFileSync('bash', ['-c',
  `printf '%s' "$1" | bash -c 'export DATABASE_URL="$(cat)"; exec "$0" -e "process.stdout.write(process.env.DATABASE_URL)"' node`, '_', url],
{ encoding: 'utf8' });
ok(got === url, 'the URL reaches the child on stdin (no command-line argument)');
ok(!/env DATABASE_URL=|-c\s+"(ALTER|CREATE) ROLE[^"]*PASSWORD/.test(fs.readFileSync(SCRIPT, 'utf8').replace(/^\s*#.*$/mg, '')),
  'the script never puts the password on a command line');

fs.rmSync(TMP, { recursive: true, force: true });
console.log(`\nAll ${passed.length} checks passed.`);
