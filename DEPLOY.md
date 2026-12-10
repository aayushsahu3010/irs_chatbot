# Deploying CHiPS-RAG on Rocky Linux

Production deployment guide for a Rocky Linux server (target: 24 cores / 64 GB RAM,
CPU-only). Code and data live in **separate** locations:

- **Code**: anywhere, e.g. `/opt/chips-rag` (this repo).
- **Data**: `/data/rag_data`, with one subfolder per pipeline
  (`/data/rag_data/chips`, `/data/rag_data/fg`, `/data/rag_data/fg2`).

Everything below is path-independent — nothing is hardcoded to a machine. Paths
resolve from the repo root and from `RAG_DATA_ROOT`.

```
Browser ──> nginx :80/443 ──> gateway :3000 (public — pick a pipeline)
                              ├─ chips → Node UI :3001 (own login) → Flask :5001 → /data/rag_data/chips/db
                              ├─ fg    → Node UI :3002 (own login) → Flask :5002 → /data/rag_data/fg/db
                              └─ fg2   → Node UI :3003 (own login) → Flask :5003 → /data/rag_data/fg2/db
```

---

## 1. Prerequisites

```bash
sudo dnf install -y git nginx
# Node.js 18+ (20 recommended)
sudo dnf module install -y nodejs:20
# uv (Python toolchain — installs Python 3.13 itself)
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc     # put ~/.local/bin on PATH
```

You do **not** need to install anything else by hand — `deploy/setup.sh` (§4)
installs **pm2** globally and the **OpenCV system libraries** (`mesa-libGL`,
`glib2`, …) that pip can't provide, then verifies `import cv2`/`fitz` so a broken
OCR setup surfaces immediately. Build tools are **not** required (the previously
vendored `better-sqlite3` is gone). To install the OpenCV libs on their own:

```bash
bash deploy/install-system-deps.sh          # add --with-tesseract only if you switch OCR_ENGINE
```

---

## 2. Get the code and data in place

```bash
sudo mkdir -p /opt/chips-rag && sudo chown "$USER" /opt/chips-rag
git clone <your-repo-url> /opt/chips-rag
cd /opt/chips-rag

# Data volume (separate from code)
sudo mkdir -p /data/rag_data && sudo chown -R "$USER" /data/rag_data
# Copy each pipeline's data into /data/rag_data/<pipeline>/
#   e.g.  rsync -a chips/ /data/rag_data/chips/   (input_pdfs, db, stage1, ... )
```

Each pipeline folder holds: `input_pdfs downloads stage1 stage2 used_files
optimization chunks db manifest.json`. The setup script creates any missing
ones; copy your existing `db/` and `input_pdfs/` in.

---

## 3. Configure `.env`

```bash
cp .env.example .env
```

Edit `.env` (repo root — the **single** config file for both Python and Node):

| Key | Set to |
|-----|--------|
| `RAG_DATA_ROOT` | `/data/rag_data` |
| `SARVAM_API_KEY_CHIPS/_FG/_FG2` | real funded keys |
| `JWT_SECRET` | `openssl rand -hex 32` output |
| `SESSION_SECRET` | `openssl rand -hex 32` (signs bot sessions; falls back to `JWT_SECRET`) |
| `CHIPS_ADMIN_PASSWORD` / `FG_ADMIN_PASSWORD` / `FG2_ADMIN_PASSWORD` | first-admin password seeded per bot — **change the defaults** |
| `NODE_ENV` | `production` |
| `PIPELINE_PUBLIC_URL` | e.g. `https://{name}.rag.example.gov` (see §6) |
| `CORS_ORIGIN` | optional; lock to your public origin |

There is **no** gateway login — the gateway is a public launcher. Each bot has its
own standalone login (admin/user roles). On first start each bot seeds one admin
from its own `<BOT>_ADMIN_USER`/`<BOT>_ADMIN_PASSWORD` (`BOT` = `CHIPS`/`FG`/`FG2`;
fg2 also accepts the legacy `GAD_ADMIN_*`). Default when unset: `admin` /
`changeme123` — set the passwords above, or change them in each bot's in-app
**Accounts** panel after first sign-in. Create more accounts from that panel.

---

## 4. Install dependencies

```bash
bash deploy/setup.sh
```

This runs `uv sync` (Python → `.venv`), fresh `npm install` in `selection/` and
`core/05_webui/nodejs/`, installs **pm2 globally** (`npm install -g pm2`) if it
isn't already, and creates the per-pipeline data directories under
`RAG_DATA_ROOT`. It is idempotent. (pm2 is the process manager, not an app
dependency — it is no longer vendored into `selection/node_modules`.)

**Embedding models** (`BAAI/bge-m3` + `bge-reranker-v2-m3`, ~2.5 GB) download
from Hugging Face on first launch into `~/.cache/huggingface`. Ensure the server
has outbound internet on first boot, or pre-seed that cache. On CPU the models
now load in fp32 automatically (fp16 is used only when CUDA is present).

---

## 5. Start with PM2

```bash
pm2 start ecosystem.config.js --env production
pm2 save
pm2 startup systemd      # prints a sudo command — run it to persist across reboots
pm2 logs chips-rag       # watch boot; first start loads models per pipeline (slow)
```

The gateway auto-launches all pipelines listed in `AUTO_LAUNCH_PIPELINES`. Each
loads its models once — with 3 pipelines expect a few minutes and a few GB of
RAM before all are ready (well within 64 GB).

Health check: `curl -s localhost:3000/health` → `{"success":true,...}`.

---

## 6. nginx reverse proxy

Two supported layouts. **Single bare IP (recommended when you have no domain):**
one origin, everything under `/pipeline/<name>/`, ports 3000-3003 kept closed.
The config is ready to use as-is — no placeholders to edit:

```bash
sudo cp deploy/nginx-subpath.conf /etc/nginx/conf.d/rag.conf
sudo nginx -t && sudo systemctl enable --now nginx
```

Set in `.env` to match (note the trailing slash), then restart the stack:

```
PIPELINE_PUBLIC_URL=http://<ip>/pipeline/{name}/
COOKIE_INSECURE=1     # only while serving plain HTTP without a cert
LOGIN_URL=/
```

```bash
pm2 restart ecosystem.config.js --update-env
```

> **Keep exactly ONE server block on :80.** A second site config that also
> defines a `/pipeline/*` location (Debian's default site, or an old hand-written
> rag.conf) can shadow this one; if that block lacks `X-Forwarded-Prefix`, the GAD
> button bounces to the gateway login. See the header comment in
> [nginx-subpath.conf](deploy/nginx-subpath.conf) and check with
> `sudo nginx -T | grep 'server_name\|default_server\|location /pipeline'`.

**Alternative — subdomain per pipeline** (when you have a domain + DNS):

```bash
sudo cp deploy/nginx.conf.example /etc/nginx/conf.d/rag.conf
sudo vi /etc/nginx/conf.d/rag.conf     # replace rag.example.gov with your domain
sudo nginx -t && sudo systemctl enable --now nginx
```

Set `PIPELINE_PUBLIC_URL=https://{name}.rag.example.gov`, then
`pm2 restart chips-rag --update-env`. Add TLS with certbot afterwards.

### Rocky Linux specifics — do not skip

```bash
# SELinux: allow nginx to proxy to the local app ports
sudo setsebool -P httpd_can_network_connect 1
# firewalld: open web ports (and 3000-3003 only if exposing ports directly)
sudo firewall-cmd --permanent --add-service=http --add-service=https
sudo firewall-cmd --reload
```

---

## 7. Performance tuning (24 cores)

Three model workers share the CPU. To stop them oversubscribing all 24 cores,
cap threads per worker in `.env`:

```
OMP_NUM_THREADS=8      # ~8 threads × 3 pipelines = 24
```

Then `pm2 restart chips-rag --update-env`.

### Vector store: embedded vs server mode

By default each pipeline uses **embedded Qdrant** — the store is a directory
(`data/<pipeline>/db`) opened directly by the backend process. That is simple and needs
no extra service, but it is **one process per store**: a CLI (ingest, reindex) cannot run
while that pipeline's backend is up, and it will refuse to start, naming the holder:

```bash
uv run python core/qdrant_store.py          # every pipeline, its store, and its owner
```

Embedded mode also loads the whole collection into RAM on open. `data/fg/db` holds
26,399 points against Qdrant's 20,000-point local-mode recommendation, and opening it
measured ~200s on the dev machine — paid on every backend start.

**Server mode removes both limits.** One container owns the storage; backends, ingest
jobs and CLIs all talk to it concurrently:

```bash
docker compose -f deploy/qdrant-server.yml up -d
```

Then set in `.env`:

```
QDRANT_MODE=remote
QDRANT_HOST=127.0.0.1
QDRANT_PORT=6333
# QDRANT_API_KEY=...      # required if the server is reachable beyond loopback
```

No code changes: `core/qdrant_store.py` reads `QDRANT_MODE` and skips the ownership lock
entirely, because the server is then the single writer.

> **Before switching, give each pipeline its own collection.** All three default to
> `db3`, which is only safe while each has a separate directory — in server mode they
> would share one collection. Set `CHIPPY_QDRANT_COLLECTION` per pipeline (or edit
> `pipelines.json`), then re-ingest into the server with
> `QDRANT_MODE=remote uv run python scripts/ingest_corpus.py`.

---

## 8. Operations

| Task | Command |
|------|---------|
| Status | `pm2 status` |
| Logs | `pm2 logs chips-rag` / per-pipeline logs in `core/05_webui/*.log` |
| Restart after `.env` change | `pm2 restart chips-rag --update-env` |
| Stop | `pm2 stop chips-rag` |
| Update code | `git pull && bash deploy/setup.sh && pm2 restart chips-rag --update-env` |
| Reconcile nginx (run after any pull) | `sudo bash deploy/apply-nginx.sh` — idempotent; removes competing configs, installs `deploy/nginx-subpath.conf` as the single source, validates, and auto-rolls-back if `nginx -t` fails |

### Notes
- Pipeline UIs (`:3001-3003`) have **no auth of their own** — access control is
  the gateway login plus your nginx/firewall. Don't expose 3001-3003 publicly
  without the reverse proxy in front.
- To run fewer pipelines, trim `AUTO_LAUNCH_PIPELINES` in `.env`.
- Windows local dev still works unchanged: leave `RAG_DATA_ROOT` unset (defaults
  to `<repo>/data`) and follow `HOW_TO_RUN.md`.
