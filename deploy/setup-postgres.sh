#!/usr/bin/env bash
# ============================================================================
#  PostgreSQL (+ pgvector) for the bots — install, create the database, set
#  DATABASE_URL in the repo's .env, and copy the existing login accounts in.
#
#  What uses it: every bot's login accounts (gad_users), and the department
#  platform on the CHiPS bot (departments, department_files, department_users);
#  pgvector is for the department bots' search (phase 3). The tables are created
#  by the Node app itself; this script installs the server and the database.
#
#  Ubuntu/Debian (apt) and Rocky/RHEL (dnf). Idempotent — safe to run again: an
#  existing DATABASE_URL for the same user/database keeps its password.
#
#  Usage (from the repo root, on the machine that runs the bots):
#    sudo bash deploy/setup-postgres.sh [--user gad] [--db gad] [--env-file PATH]
#                                       [--no-pgvector] [--no-migrate]
#
#  Steps:
#    1. install the server (+ pgvector), start it, enable it at boot
#       (listens on localhost only — nothing is opened to the network)
#    2. create the role + database; CREATE EXTENSION vector
#    3. write DATABASE_URL into .env (backup first; the password is generated
#       and never printed)
#    4. check the app's login works over 127.0.0.1
#    5. copy the accounts from data/<bot>/auth/users.json into PostgreSQL and
#       list the admins per bot
#
#  !! Restart the bots only AFTER step 5. With DATABASE_URL set, a bot whose
#     PostgreSQL table has no admin creates "admin" with a default password.
#     Then:  ./run.sh restart
# ============================================================================
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_USER="gad"
DB_NAME="gad"
ENV_FILE="$REPO/.env"
WITH_VECTOR=1
MIGRATE=1
PGDG_MAJOR=16          # used only when the OS has no pgvector package

log()  { echo "[pg-setup] $*"; }
warn() { echo "[pg-setup] WARNING: $*" >&2; }
die()  { echo "[pg-setup] ERROR: $*" >&2; exit 1; }

# ── helpers (also used by tests/test_setup_postgres.js) ─────────────────────

valid_name() { [[ "$1" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; }

# The password of an existing local DATABASE_URL for this user + database, if any.
existing_password() {   # <env-file> <user> <db>
  local file="$1" user="$2" db="$3" line url
  [ -f "$file" ] || return 1
  line="$(grep -E '^[[:space:]]*DATABASE_URL=' "$file" | tail -n 1)" || return 1
  url="${line#*=}"; url="${url%\"}"; url="${url#\"}"; url="${url%\'}"; url="${url#\'}"
  if [[ "$url" =~ ^postgres(ql)?://([^:/@]+):([^@]+)@(127\.0\.0\.1|localhost)(:5432)?/([^?[:space:]]+) ]]; then
    if [ "${BASH_REMATCH[2]}" = "$user" ] && [ "${BASH_REMATCH[6]}" = "$db" ]; then
      printf '%s' "${BASH_REMATCH[3]}"
      return 0
    fi
  fi
  return 1
}

# Set KEY=VALUE in an env file: replaces an existing KEY= line, else appends.
# Rewrites in place (same file, owner and mode); others lose read access.
set_env_var() {         # <env-file> <key> <value>
  local file="$1" key="$2" value="$3" tmp
  tmp="$(mktemp)" || return 1
  if [ -f "$file" ]; then
    awk -v k="$key" -v v="$value" '
      BEGIN { done = 0 }
      $0 ~ "^[[:space:]]*" k "=" { if (!done) { print k "=" v; done = 1 }; next }
      { print }
      END { if (!done) print k "=" v }' "$file" > "$tmp" || { rm -f "$tmp"; return 1; }
    cat "$tmp" > "$file"
  else
    printf '%s=%s\n' "$key" "$value" > "$file"
    chmod 600 "$file"
  fi
  rm -f "$tmp"
  chmod o-rwx "$file" 2>/dev/null || true
}

psql_admin() { ( cd /tmp && sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 "$@" ); }

# ── 1. install ───────────────────────────────────────────────────────────────

install_apt() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y || die "apt-get update failed"
  local major=""
  # A cluster already here (e.g. installed earlier) decides the version.
  if command -v pg_lsclusters >/dev/null 2>&1; then
    major="$(pg_lsclusters -h 2>/dev/null | awk 'NR==1 {print $1}')"
  fi
  if [ -z "$major" ]; then
    major="$(apt-cache depends postgresql 2>/dev/null | grep -oE 'postgresql-[0-9]+' | head -n 1 | grep -oE '[0-9]+')"
  fi
  [ -n "$major" ] || die "could not tell which PostgreSQL version this OS offers"

  local want_vector=0
  if [ "$WITH_VECTOR" = 1 ]; then
    if apt-cache show "postgresql-$major-pgvector" >/dev/null 2>&1; then
      want_vector=1
    else
      # The OS has no pgvector for its PostgreSQL: use the PostgreSQL project's own
      # apt repository (apt.postgresql.org), set up by its official script.
      log "pgvector is not in this OS's packages — adding the PostgreSQL project's apt repository (apt.postgresql.org)"
      apt-get install -y postgresql-common ca-certificates || die "could not install postgresql-common"
      /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y || die "could not add apt.postgresql.org"
      if ! pg_lsclusters -h 2>/dev/null | grep -q .; then major="$PGDG_MAJOR"; fi
      want_vector=1
    fi
  fi

  log "installing PostgreSQL $major$([ "$want_vector" = 1 ] && echo ' + pgvector')..."
  local pkgs=("postgresql-$major" "postgresql-client-$major")
  [ "$want_vector" = 1 ] && pkgs+=("postgresql-$major-pgvector")
  apt-get install -y "${pkgs[@]}" || die "apt-get install ${pkgs[*]} failed"
  # Debian/Ubuntu create the cluster on install; it listens on localhost and
  # accepts passwords (scram-sha-256) over 127.0.0.1.
  systemctl enable --now postgresql || die "could not start postgresql"
}

install_dnf() {
  log "installing postgresql-server..."
  dnf install -y postgresql-server postgresql-contrib || die "dnf install failed"
  local pgdata="/var/lib/pgsql/data"
  if [ ! -f "$pgdata/PG_VERSION" ]; then
    log "initialising the database cluster..."
    postgresql-setup --initdb || die "initdb failed"
  fi
  # RHEL's default pg_hba uses 'ident' for TCP, which refuses DATABASE_URL's password.
  local hba="$pgdata/pg_hba.conf"
  if [ -f "$hba" ] && ! grep -qE '^\s*host\s+all\s+all\s+127\.0\.0\.1/32\s+(md5|scram-sha-256)' "$hba"; then
    # md5 also accepts scram-sha-256 passwords, and PostgreSQL 13 (Rocky 9's
    # default) still stores md5 ones.
    log "password login for 127.0.0.1 in pg_hba.conf (backup: pg_hba.conf.bak)"
    cp -n "$hba" "$hba.bak"
    sed -i -E 's#^(host\s+all\s+all\s+127\.0\.0\.1/32\s+)\w+#\1md5#' "$hba"
    sed -i -E 's#^(host\s+all\s+all\s+::1/128\s+)\w+#\1md5#' "$hba"
  fi
  systemctl enable --now postgresql || die "could not start postgresql"
  systemctl reload postgresql 2>/dev/null || systemctl restart postgresql
  if [ "$WITH_VECTOR" = 1 ] && ! dnf install -y pgvector 2>/dev/null; then
    warn "pgvector is not in this OS's repositories; the department bots' search (phase 3) will need it."
  fi
}

# ── main ─────────────────────────────────────────────────────────────────────

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --user) DB_USER="$2"; shift 2 ;;
      --db) DB_NAME="$2"; shift 2 ;;
      --env-file) ENV_FILE="$2"; shift 2 ;;
      --no-pgvector) WITH_VECTOR=0; shift ;;
      --no-migrate) MIGRATE=0; shift ;;
      --password) die "--password is no longer taken (it would show in the process list); the password is generated, or kept from .env" ;;
      *) die "unknown option: $1" ;;
    esac
  done
  [ "$(id -u)" -eq 0 ] || die "run as root: sudo bash deploy/setup-postgres.sh"
  valid_name "$DB_USER" || die "invalid --user (lower-case letters, digits, _)"
  valid_name "$DB_NAME" || die "invalid --db (lower-case letters, digits, _)"
  local owner="${SUDO_USER:-root}"

  # 1. install
  if command -v apt-get >/dev/null 2>&1; then install_apt
  elif command -v dnf >/dev/null 2>&1; then install_dnf
  else die "neither apt-get nor dnf found"
  fi
  for _ in $(seq 1 30); do psql_admin -tAc 'SELECT 1' >/dev/null 2>&1 && break; sleep 1; done
  psql_admin -tAc 'SELECT 1' >/dev/null 2>&1 || die "PostgreSQL does not answer"
  log "server: $(psql_admin -tAc 'SHOW server_version'), listening on: $(psql_admin -tAc 'SHOW listen_addresses')"

  # 2. role + database (+ vector)
  local pass kept=0
  if pass="$(existing_password "$ENV_FILE" "$DB_USER" "$DB_NAME")"; then
    kept=1
    log "keeping the password of the DATABASE_URL already in $(basename "$ENV_FILE")"
  else
    pass="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
  fi
  # SQL goes in on stdin, so the password never appears in the process list.
  if [ "$(psql_admin -tAc "SELECT 1 FROM pg_roles WHERE rolname='${DB_USER}'")" = "1" ]; then
    printf "ALTER ROLE %s WITH LOGIN PASSWORD '%s';\n" "$DB_USER" "$pass" | psql_admin >/dev/null || die "could not set the role's password"
    log "role ${DB_USER}: exists, password set"
  else
    printf "CREATE ROLE %s WITH LOGIN PASSWORD '%s';\n" "$DB_USER" "$pass" | psql_admin >/dev/null || die "could not create role ${DB_USER}"
    log "role ${DB_USER}: created"
  fi
  if [ "$(psql_admin -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'")" = "1" ]; then
    log "database ${DB_NAME}: exists, left as it is"
  else
    psql_admin -c "CREATE DATABASE ${DB_NAME} OWNER ${DB_USER};" || die "could not create database ${DB_NAME}"
    log "database ${DB_NAME}: created"
  fi
  if [ "$WITH_VECTOR" = 1 ]; then
    if psql_admin -d "$DB_NAME" -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null 2>&1; then
      log "pgvector: $(psql_admin -d "$DB_NAME" -tAc "SELECT extversion FROM pg_extension WHERE extname='vector'")"
    else
      warn "CREATE EXTENSION vector failed — pgvector is not installed for this PostgreSQL."
    fi
  fi

  # 3. DATABASE_URL in .env
  local url="postgres://${DB_USER}:${pass}@127.0.0.1:5432/${DB_NAME}"
  if [ "$kept" = 0 ]; then
    local created=1
    if [ -f "$ENV_FILE" ]; then
      created=0
      cp -p "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d-%H%M%S)"
      log "backup: $(basename "$ENV_FILE").bak.<time>"
    fi
    set_env_var "$ENV_FILE" DATABASE_URL "$url" || die "could not write $ENV_FILE"
    [ "$created" = 1 ] && chown "$owner" "$ENV_FILE" 2>/dev/null
    log "DATABASE_URL written to $ENV_FILE (password not shown)"
  fi

  # 4. the app's own login, over TCP as the app connects
  if PGPASSWORD="$pass" psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -tAc 'SELECT 1' >/dev/null 2>&1; then
    log "login check: ${DB_USER}@127.0.0.1/${DB_NAME} works"
  else
    die "login check failed for ${DB_USER}@127.0.0.1/${DB_NAME} — see the server log (journalctl -u postgresql)"
  fi

  # 5. accounts: copy users.json into PostgreSQL BEFORE the bots restart
  if [ "$MIGRATE" = 1 ]; then
    local node=""
    node="$(command -v node 2>/dev/null)" \
      || node="$(sudo -u "$owner" -H bash -lc 'command -v node' 2>/dev/null)" || node=""
    if [ -n "$node" ]; then
      log "copying login accounts into PostgreSQL..."
      # DATABASE_URL goes in on stdin (never on a command line, where ps would show it).
      ( cd "$REPO" && printf '%s' "$url" | sudo -u "$owner" -H bash -c \
          'export DATABASE_URL="$(cat)"; exec "$0" core/05_webui/nodejs/gad/migrate-users-to-pg.js' "$node" ) \
        || die "copying the accounts failed — do NOT restart the bots yet"
    else
      warn "node not found — run this yourself BEFORE restarting the bots:"
      warn "  node core/05_webui/nodejs/gad/migrate-users-to-pg.js"
    fi
    local admins
    admins="$(psql_admin -d "$DB_NAME" -tA -F ' ' -c \
      "SELECT pipeline, COUNT(*) FILTER (WHERE role='admin'), COUNT(*) FROM gad_users GROUP BY pipeline ORDER BY pipeline" 2>/dev/null)"
    for bot in chips fg fg2; do
      local row; row="$(printf '%s\n' "$admins" | awk -v b="$bot" '$1==b')"
      if [ -n "$row" ] && [ "$(echo "$row" | awk '{print $2}')" -gt 0 ]; then
        log "accounts in PostgreSQL — $bot: $(echo "$row" | awk '{print $2}') admin(s), $(echo "$row" | awk '{print $3}') total"
      else
        local P; P="$(echo "$bot" | tr a-z A-Z)"
        warn "$bot has NO admin in PostgreSQL. On restart it creates one from ${P}_ADMIN_USER/${P}_ADMIN_PASSWORD"
        warn "  in .env — or, if those are unset, \"admin\" with a default password. Set them before restarting."
      fi
    done
  fi

  echo
  log "done. Next: ./run.sh restart   (the bots then use PostgreSQL)"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
