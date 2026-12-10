# Productionization checklist

What a fresh clone needs before it is safe and fully functional in production.
Everything below is configured through the repo-root `.env` (copy from
`.env.example`) and the per-service templates (`core/05_webui/nodejs/.env.example`,
`selection/.env.example`). **Never commit a real `.env`** — only the
`*.env.example` templates are tracked.

Order is roughly by "what breaks without it". Each item says the keys to set and
what stays broken until you do.

---

## 0. Rotate the shipped/leaked secrets FIRST  🔴

The Sarvam API key was present in this repo's local `.env` during development and
may exist in earlier git history. **Treat it as compromised and rotate it** before
going live:

1. Generate fresh keys at <https://dashboard.sarvam.ai> (one per department).
2. Put them in the new `.env` (`SARVAM_API_KEY_CHIPS/_FG/_FG2`).
3. Revoke the old key in the Sarvam dashboard.
4. Generate fresh `JWT_SECRET` / `SESSION_SECRET` (`openssl rand -hex 32`).

The tracked code only ever reads keys from the environment (`os.getenv`), so no
key is in the current tree — but history is forever. Rotate.

---

## 1. LLM — answers won't generate without this  🔴

| Key | Purpose |
|-----|---------|
| `SARVAM_API_KEY_CHIPS` / `_FG` / `_FG2` | One Sarvam key per bot (segregated billing). Powers `sarvam-105b` generation **and** the OCR fallback. |

Optional local LLM via [Ollama](https://ollama.com) (recommended). It runs the
cheap structured steps (thinking-mode PLAN / ASSESS, metadata) **and** is the
fallback that keeps the bot answering when Sarvam is unreachable / out of credits.
Auto-detected when Ollama is running with the model pulled — no key needed.

| Key | Default | Purpose |
|-----|---------|---------|
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint. |
| `LOCAL_MODEL` | `qwen3:4b-instruct` | Model used. Pull it once: `ollama pull qwen3:4b-instruct`. |
| `LOCAL_NO_THINK` | `1` | Suppress chain-of-thought (keeps `content` non-empty/fast). |

Without Sarvam **and** without Ollama, retrieval still works but no answer text is produced.

---

## 2. Auth signing secret — the gateway refuses to boot without it  🔴

| Key | Purpose |
|-----|---------|
| `JWT_SECRET` | **Required.** Signs sessions; the selection server exits on start if unset. `openssl rand -hex 32`. |
| `JWT_EXPIRY` | Session lifetime (default `8h`). |
| `SESSION_SECRET` | Optional dedicated bot-session secret; falls back to `JWT_SECRET`. |

---

## 3. Login (username / password) — per-bot admin  🟠

Each bot (chips/fg/fg2) has its **own** standalone login. On first boot each seeds
one admin from its own vars; set these or you get the insecure built-in default
`admin / changeme123`:

| Key (per bot prefix `CHIPS_` / `FG_` / `FG2_`) | Purpose |
|-----|---------|
| `<BOT>_ADMIN_USER` | Seed admin username. |
| `<BOT>_ADMIN_PASSWORD` | Seed admin password (**change from default**). |
| `<BOT>_ADMIN_EMAIL` / `<BOT>_ADMIN_MOBILE` | Optional — enables OTP login/reset for that admin. |

Additional accounts are provisioned from the in-app **Accounts** panel after you sign in.

### Account store (PostgreSQL) — required for signup + managed accounts  🟠
| Key | Purpose |
|-----|---------|
| `DATABASE_URL` | e.g. `postgres://gad:secret@127.0.0.1:5432/gad`. All three bots share ONE DB, isolated by a `pipeline` column. Tables auto-create on first boot. |
| `PGSSLMODE=require` | If using managed Postgres over TLS. |

One-time import of any file-based users: `npm run migrate-users`.

---

## 4. Signup + Email OTP (SMTP) — required for self-service accounts  🟠

Signup confirms the account via an emailed **link**; email OTP login/reset uses the
same SMTP. Without SMTP these run in **mock mode** (the link/code is only printed to
the server log — dev only, nobody receives anything).

| Key | Purpose |
|-----|---------|
| `SMTP_HOST` | Enables real email as soon as it is set. |
| `SMTP_PORT` | `465` = implicit TLS, `587` = STARTTLS. |
| `SMTP_SECURE` | `true` forces implicit TLS. |
| `SMTP_USER` / `SMTP_PASSWORD` | SMTP credentials. |
| `SMTP_FROM_EMAIL` / `SMTP_SENDER_NAME` | From address / display name. |
| `PIPELINE_PUBLIC_URL` | Public base URL the confirmation link points at (no trailing slash). |
| `SIGNUP_EMAIL_DOMAINS` | Who may self-register (default `gov.in,nic.in`; narrow to e.g. `cg.gov.in`). |

> ⚠️ A confirmed address currently grants immediate **read-only user** access — there is
> no admin-approval step. Narrow `SIGNUP_EMAIL_DOMAINS`, or add an approval gate, if that
> is too broad. See [`signup-flow`] notes.

---

## 5. SMS OTP (CDAC MSDG gateway) — optional passwordless SMS login  🟢

Not used by signup (which only stores the number). Enables SMS OTP login/reset.
Requires your department's own CDAC credentials **and** a DLT-approved template;
the text must match the template exactly or the government gateway drops it.
Without these, SMS OTP runs in mock mode (code printed to log).

| Key | Purpose |
|-----|---------|
| `SMS_USERNAME` / `SMS_PASSWORD` | CDAC account. |
| `SMS_SENDER_ID` | Your DLT-registered 6-char header (e.g. `CGGOVT`). |
| `SMS_SECURE_KEY` | CDAC secure key. |
| `SMS_OTP_TEMPLATE_ID` | DLT template id. |
| `SMS_OTP_TEMPLATE_TEXT` | Must match the DLT template exactly; `{code}`/`{mins}` are substituted. |
| `SMS_GATEWAY_URL` | Only if CDAC gives a non-default endpoint. |

Tuning (optional, sane defaults in code): `OTP_TTL_SECONDS`, `OTP_MAX_ATTEMPTS`,
`OTP_DAILY_CAP`, `OTP_RESEND_COOLDOWN_SECONDS`.

---

## 6. Reverse proxy, TLS, CORS  🟠

| Key | Purpose |
|-----|---------|
| `PORT` | Selection gateway port (default `3000`); bots use 3001–3003, Flask 5001–5003. |
| `NODE_ENV=production` | Production mode. |
| `PIPELINE_PUBLIC_URL` | Public URL template the browser is sent to after picking a bot, e.g. `http://<ip>/pipeline/{name}/` or `https://{name}.rag.example.gov`. |
| `LOGIN_URL=/` | Where unauthenticated users are sent (root behind a single-origin proxy). |
| `CORS_ORIGIN` | Lock allowed origins (leave unset behind a same-origin proxy). |
| `COOKIE_INSECURE=1` | **Only** if serving plain HTTP (no TLS) — else Secure cookies break login. Remove once HTTPS is in place. |
| `AUTO_LAUNCH_PIPELINES=chips,fg,fg2` | Which bots the gateway starts. |

Sample nginx configs: `deploy/nginx.conf.example` (subdomain/port) and
`deploy/nginx-subpath.conf` (single origin, sub-path, ports closed). **Terminate TLS**
at nginx and drop `COOKIE_INSECURE`.

---

## 7. Data location & performance

| Key | Purpose |
|-----|---------|
| `RAG_DATA_ROOT` | Base dir for every bot's data. Unset → `<repo>/data` (fine for the shipped corpus). |
| `OMP_NUM_THREADS` | Cap CPU threads per model worker so 3 bots don't oversubscribe cores. |
| `PYTHON_EXE` | Override the interpreter for spawned Flask workers (auto-detected as the venv otherwise). |

---

## Go-live checklist

- [ ] **Rotate** the Sarvam key and generate fresh `JWT_SECRET` / `SESSION_SECRET` (§0).
- [ ] Set the three `SARVAM_API_KEY_*` (§1); optionally stand up Ollama + `LOCAL_MODEL`.
- [ ] Set `JWT_SECRET` (§2).
- [ ] Change every `<BOT>_ADMIN_PASSWORD` off the default; stand up PostgreSQL + `DATABASE_URL` (§3).
- [ ] Configure SMTP; set `PIPELINE_PUBLIC_URL` and `SIGNUP_EMAIL_DOMAINS` (§4).
- [ ] (Optional) Configure CDAC SMS for SMS OTP (§5).
- [ ] Put nginx + TLS in front; set `NODE_ENV=production`, `CORS_ORIGIN`, `LOGIN_URL`; remove `COOKIE_INSECURE` (§6).
- [ ] Run `python scripts/ingest_corpus.py` to build the vector DB, then smoke-test a query per bot.
- [ ] Confirm no `data/**/.env` or secret is tracked: `git ls-files | grep -i env` shows only `*.env.example`.

[`signup-flow`]: README.md
