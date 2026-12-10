"""Supervise native development services from a single terminal."""

import logging
import os
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from psycopg import Error, connect
from psycopg.conninfo import conninfo_to_dict

from .storage import Store
from .vector_store import VectorStoreError

logger = logging.getLogger(__name__)


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def wait_ready(client, url, processes, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for label, process in processes:
            if process.poll() is not None:
                raise RuntimeError(f"{label} exited. Check the startup output.")
        try:
            if client.get(url).is_success:
                return
        except httpx.RequestError:
            pass
        time.sleep(.25)
    raise RuntimeError("Startup timed out. Check the service output above.")


def listening(host, port):
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except (ConnectionRefusedError, TimeoutError):
        return False


def ensure_qdrant(settings, client, stack):
    address = urlsplit(settings.qdrant_url)
    if (address.scheme != "http" or address.hostname not in {"127.0.0.1", "localhost"}
            or address.path.rstrip("/") or address.query or address.fragment):
        return
    health = settings.qdrant_url.rstrip("/") + "/healthz"
    if listening(address.hostname, address.port or 80):
        if client.get(health).is_success:
            return
        raise RuntimeError("The configured local Qdrant address is occupied or unhealthy.")
    default = settings.storage / "tools" / "qdrant" / ("qdrant.exe" if os.name == "nt" else "qdrant")
    executable = Path(os.getenv("DISASTER_QDRANT_EXECUTABLE", str(default))).resolve()
    if not executable.is_file():
        raise RuntimeError("Start your Qdrant service or set DISASTER_QDRANT_EXECUTABLE to its native binary.")
    working = settings.storage / "qdrant"
    working.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, "QDRANT__SERVICE__HOST": "127.0.0.1",
                   "QDRANT__SERVICE__HTTP_PORT": str(address.port or 80),
                   "QDRANT__TELEMETRY_DISABLED": "true"}
    if settings.qdrant_key:
        environment["QDRANT__SERVICE__API_KEY"] = settings.qdrant_key
    process = subprocess.Popen([str(executable)], cwd=working, env=environment)
    stack.callback(stop, process)
    wait_ready(client, health, [("Qdrant", process)])


def start_local(settings):
    if not settings.development:
        raise SystemExit("Set DISASTER_DEVELOPMENT=true for the local launcher.")
    try:
        config = conninfo_to_dict(settings.dsn)
        if (config.get("dbname") != "disaster_kb"
                or config.get("host") not in {"127.0.0.1", "localhost", "::1"}
                or config.get("hostaddr", "127.0.0.1") not in {"127.0.0.1", "::1"}):
            raise SystemExit("The local launcher requires a local disaster_kb PostgreSQL database.")
        with connect(settings.dsn, connect_timeout=4) as connection:
            database = connection.execute("SELECT current_database()").fetchone()[0]
    except Error as error:
        if "no password supplied" in str(error).lower():
            raise SystemExit("PostgreSQL requires a password. Set the chatbot login in DISASTER_DATABASE_URL in .env.disaster.") from None
        raise SystemExit("Could not connect to PostgreSQL. Check the chatbot database and login in .env.disaster.") from None
    if database != "disaster_kb":
        raise SystemExit("The local launcher only migrates the dedicated disaster_kb database.")

    with ExitStack() as stack:
        client = stack.enter_context(httpx.Client(timeout=1, trust_env=False))
        try:
            if listening("127.0.0.1", 5050):
                raise RuntimeError("Port 5050 is already in use. Stop the existing web app before starting another.")
            if settings.qdrant_url:
                ensure_qdrant(settings, client, stack)
            store = Store(settings)
            try:
                store.migrate()
            finally:
                store.pool.close()
                if store.vectors:
                    store.vectors.client.close()

            processes = []
            for command in ("worker", "serve"):
                process = subprocess.Popen([sys.executable, "-m", "disaster_app", command])
                stack.callback(stop, process)
                processes.append((command, process))
            wait_ready(client, "http://127.0.0.1:5050/health/ready", processes)
            logger.info("Chat: http://127.0.0.1:5050/ and admin: http://127.0.0.1:5050/admin")
            logger.info("Press Ctrl+C to stop the services started by this launcher.")
            while True:
                for label, process in processes:
                    if process.poll() is not None:
                        raise RuntimeError(f"{label} stopped. Check the service output above.")
                time.sleep(.5)
        except KeyboardInterrupt:
            logger.info("Stopping local chatbot services.")
        except (RuntimeError, VectorStoreError, OSError, httpx.RequestError, Error) as error:
            message = str(error) if isinstance(error, (RuntimeError, VectorStoreError)) else "Local startup failed. Check the PostgreSQL and Qdrant settings."
            raise SystemExit(message) from None
