'use strict';

/**
 * Tests for the signup gate: government-email matching, verification state, the
 * stateless confirmation token, and (against a real Postgres) the store CRUD.
 *
 * Run:  node tests/test_signup_auth.js
 *
 * These are the pieces where a subtle bug has asymmetric cost — too strict locks
 * legitimate officials out of their own system, too loose lets anyone self-provision
 * access to internal department circulars. So the domain matcher is tested against
 * real bypass shapes (suffix tricks, lookalike domains, embedded @) rather than just
 * a happy path.
 *
 * The pure checks (email allowlist, verification state, tokens) always run — they
 * touch no database. The store CRUD checks need PostgreSQL and run only when a
 * connection is configured (DATABASE_URL or PG* vars); otherwise they are SKIPPED so
 * the pure suite still passes in a DB-less checkout. They use a THROWAWAY pipeline
 * ('test_signup') and delete their own rows at the end, so no real bot is touched.
 */

const assert = require('assert');
const path = require('path');

process.env.JWT_SECRET = process.env.JWT_SECRET || 'test-secret-not-used-in-production';
process.env.PIPELINE = 'test_signup';           // throwaway; never a real bot's data
delete process.env.SIGNUP_EMAIL_DOMAINS;

const GAD = path.join(__dirname, '..', 'core', '05_webui', 'nodejs', 'gad');
const store = require(path.join(GAD, 'store'));
const verifytoken = require(path.join(GAD, 'verifytoken'));
const db = require(path.join(GAD, 'db'));

const passed = [];
function check(cond, label) {
  assert.ok(cond, label);
  passed.push(label);
  console.log(`PASS: ${label}`);
}

// ── 1. default: any valid email address may sign up (pure) ───────────────────
for (const any of ['user@gmail.com', 'officer@cg.gov.in', 'a.b@outlook.in', 'MiXeD@Example.COM']) {
  check(store.isGovEmail(any) === true, `default: accepts ${any}`);
}
for (const bad of ['plainstring', '', 'no@domain', 'two@@at.com', 'space @x.com']) {
  check(store.isGovEmail(bad) === false, `default: rejects invalid ${bad || '(empty)'}`);
}
check(store.allowedEmailDomains().length === 0 && /valid email/.test(store.govEmailError()),
  'default: no domain list, a plain "valid email" message');

// ── 1b. SIGNUP_EMAIL_DOMAINS=gov.in,nic.in: government addresses only ────────
process.env.SIGNUP_EMAIL_DOMAINS = 'gov.in,nic.in';
for (const good of [
  'officer@cg.gov.in', 'x@gov.in', 'a.b@finance.cg.gov.in', 'user@nic.in',
  'someone@dept.nic.in', 'MiXeD@CG.GOV.IN',
]) {
  check(store.isGovEmail(good) === true, `accepts ${good}`);
}

// The bypasses that matter. A naive endsWith('gov.in') accepts every one of these.
for (const bad of [
  'user@notgov.in',            // suffix without a dot boundary
  'user@mygov.in',             // ditto
  'user@gov.in.attacker.com',  // real domain is attacker.com
  'user@nic.in.evil.co',       // ditto
  'user@gmail.com',
  'user@gov.uk',
  'user@fakegov.in',
  'plainstring',
  '',
]) {
  check(store.isGovEmail(bad) === false, `rejects ${bad || '(empty)'}`);
}

check(/@gov\.in or @nic\.in/.test(store.govEmailError()), 'restricted: the message names the domains');

// ── 2. the allowlist is configurable (pure) ─────────────────────────────────
process.env.SIGNUP_EMAIL_DOMAINS = 'cg.gov.in';
check(store.isGovEmail('a@cg.gov.in') === true, 'override: cg.gov.in still accepted');
check(store.isGovEmail('a@nic.in') === false, 'override: nic.in now rejected');
check(store.isGovEmail('a@sub.cg.gov.in') === true, 'override: subdomain of the allowed domain accepted');
process.env.SIGNUP_EMAIL_DOMAINS = ' @gov.in , nic.in ';
check(store.isGovEmail('a@gov.in') === true, 'override tolerates spaces and a leading @');
delete process.env.SIGNUP_EMAIL_DOMAINS;

// ── 3. verification state, incl. the back-compat rule (pure) ────────────────
// A MISSING flag must read as verified: admin-provisioned accounts store NULL and
// must not be locked out.
check(store.isEmailVerified({ username: 'legacy' }) === true,
      'account with no emailVerified field counts as verified (back-compat)');
check(store.isEmailVerified({ username: 'x', emailVerified: true }) === true, 'explicit true is verified');
check(store.isEmailVerified({ username: 'x', emailVerified: false }) === false, 'explicit false is unverified');

// ── 4. the confirmation token (pure) ────────────────────────────────────────
const tok = verifytoken.issue('test.officer');
const v = verifytoken.verify(tok);
check(v.ok === true && v.username === 'test.officer', 'valid token verifies to its username');

check(verifytoken.verify(tok + 'x').ok === false, 'tampered signature rejected');
check(verifytoken.verify('').ok === false, 'empty token rejected');
check(verifytoken.verify('garbage').ok === false, 'malformed token rejected');
check(verifytoken.verify(null).ok === false, 'null token rejected');

// Expiry must actually be enforced, not just present in the payload.
check(verifytoken.verify(verifytoken.issue('test.officer', -10)).ok === false,
      'expired token rejected');

// A token minted for one bot must not verify an account on another — same isolation
// rule the session cookie follows.
const forOtherBot = verifytoken.issue('test.officer');
process.env.PIPELINE = 'chips';
delete require.cache[require.resolve(path.join(GAD, 'verifytoken'))];
const vtChips = require(path.join(GAD, 'verifytoken'));
check(vtChips.verify(forOtherBot).ok === false, 'token from another pipeline is rejected');
process.env.PIPELINE = 'test_signup';

// ── 5. store CRUD against PostgreSQL (skipped without a DB) ──────────────────
async function dbTests() {
  await db.init();
  // Start clean in case a previous aborted run left rows behind.
  await db.query(`DELETE FROM gad_users WHERE pipeline = 'test_signup'`);

  const created = await store.signupUser({
    username: 'test.officer', password: 'a-long-enough-password',
    email: 'test.officer@cg.gov.in', mobile: '9876543210',
  });
  check(created.username === 'test.officer', 'signup creates the account');
  check(created.role === 'user', 'signup forces role=user (cannot mint an admin)');
  check(store.isEmailVerified(await store.getUser('test.officer')) === false, 'new signup starts UNVERIFIED');
  check((await store.getUser('test.officer')).mobile === '9876543210', 'mobile is stored for later SMS OTP');

  await assert.rejects(
    () => store.signupUser({ username: 'bad.actor', password: 'a-long-enough-password', email: 'bad@gmail.com' }),
    /government email/i, 'non-government email rejected at signup');
  check(true, 'signup rejects a non-government email');

  await assert.rejects(
    () => store.signupUser({ username: 'no.mail', password: 'a-long-enough-password', email: '' }),
    /required/i, 'email is mandatory at signup');
  check(true, 'signup requires an email address');

  // Signup must not become a way to bypass the admin path's own rules.
  await assert.rejects(
    () => store.signupUser({ username: 'shorty', password: 'short', email: 'shorty@cg.gov.in' }),
    /8 characters/i, 'password minimum still enforced');
  check(true, 'signup still enforces the password minimum');

  // A duplicate username must be rejected by the DB constraint.
  await assert.rejects(
    () => store.signupUser({ username: 'test.officer', password: 'a-long-enough-password', email: 'other@cg.gov.in' }),
    /already exists/i, 'duplicate username rejected');
  check(true, 'signup rejects a duplicate username');

  // Confirming flips the flag, idempotently.
  await store.markEmailVerified('test.officer');
  check(store.isEmailVerified(await store.getUser('test.officer')) === true, 'markEmailVerified flips the flag');
  await store.markEmailVerified('test.officer');
  check(store.isEmailVerified(await store.getUser('test.officer')) === true, 'marking twice is idempotent');

  // Lookup by any identifier reaches the same record.
  check((await store.getUserByIdentifier('test.officer@cg.gov.in')).username === 'test.officer',
        'getUserByIdentifier finds the account by email');
  check((await store.getUserByIdentifier('9876543210')).username === 'test.officer',
        'getUserByIdentifier finds the account by mobile');

  // Clean up so a real DB is left untouched.
  await db.query(`DELETE FROM gad_users WHERE pipeline = 'test_signup'`);
  await db.close();
}

(async () => {
  if (db.haveConfig()) {
    try {
      await dbTests();
    } catch (err) {
      console.error(`\nDB TESTS FAILED: ${err.message}`);
      await db.close().catch(() => {});
      process.exit(1);
    }
    console.log(`\nALL ${passed.length} SIGNUP/AUTH TESTS PASSED (incl. PostgreSQL store)`);
  } else {
    console.log('\nSKIPPED store CRUD tests — no PostgreSQL configured (set DATABASE_URL to run them).');
    console.log(`ALL ${passed.length} PURE SIGNUP/AUTH TESTS PASSED`);
  }
})();
