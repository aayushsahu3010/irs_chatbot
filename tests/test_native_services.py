"""Opt-in integration test against fresh native PostgreSQL and Qdrant processes."""

import os
import json
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace

import httpx
from psycopg import connect

from disaster_app.config import Settings
from disaster_app.storage import Store


PG_BIN = os.getenv("DISASTER_TEST_PG_BIN")
QDRANT_EXE = os.getenv("DISASTER_TEST_QDRANT_EXE")
TOKENIZER = os.getenv("DISASTER_TEST_TOKENIZER")


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for(probe):
    for attempt in range(80):
        try:
            if probe():
                return
        except (OSError, httpx.HTTPError):
            pass
        time.sleep(.2)
    raise RuntimeError("Native fixture service did not become ready")


class FixtureProvider:
    def embed(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]

    def chat(self, messages, **kwargs):
        request = json.loads(messages[-1]["content"])
        if "passages" not in request:
            return '{"answer":""}'
        first = request["passages"][0]
        return json.dumps({"evidence": [{"id": first["id"], "quote": first["text"]}]})


@unittest.skipUnless(PG_BIN and QDRANT_EXE and TOKENIZER, "native service paths are not configured")
class NativeServicesTests(unittest.TestCase):
    def test_ingest_review_publish_search_and_reindex(self):
        with tempfile.TemporaryDirectory(prefix="disaster-native-") as folder:
            root = Path(folder)
            pg = Path(PG_BIN).resolve()
            binary = Path(QDRANT_EXE).resolve()
            tokenizer = Path(TOKENIZER).resolve()
            password = token_hex(24)
            secret = root / "pg-password"
            secret.write_text(password + "\n", encoding="ascii")
            subprocess.run([str(pg / "initdb.exe"), "-D", str(root / "pg"),
                            "--username=disaster_fixture", "--auth=scram-sha-256",
                            "--pwfile=" + str(secret), "--encoding=UTF8", "--locale=C"],
                           capture_output=True, check=True, timeout=60)
            secret.unlink()
            pg_port, q_port, grpc_port = free_port(), free_port(), free_port()
            dsn = f"postgresql://disaster_fixture:{password}@127.0.0.1:{pg_port}/postgres"
            q_url = f"http://127.0.0.1:{q_port}"
            env = {**os.environ, "QDRANT__SERVICE__HOST": "127.0.0.1",
                   "QDRANT__SERVICE__HTTP_PORT": str(q_port), "QDRANT__SERVICE__GRPC_PORT": str(grpc_port),
                   "QDRANT__TELEMETRY_DISABLED": "true"}

            def pg_ready():
                try:
                    with connect(dsn, connect_timeout=1):
                        return True
                except OSError:
                    return False

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            with subprocess.Popen([str(pg / "postgres.exe"), "-D", str(root / "pg"),
                                   "-h", "127.0.0.1", "-p", str(pg_port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=flags) as postgres:
                try:
                    wait_for(pg_ready)
                    with subprocess.Popen([str(binary)], cwd=root, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          creationflags=flags) as qdrant:
                        try:
                            wait_for(lambda: httpx.get(q_url + "/healthz", timeout=1).is_success)
                            self.exercise(dsn, q_url, root, tokenizer)
                        finally:
                            qdrant.terminate()
                finally:
                    subprocess.run([str(pg / "pg_ctl.exe"), "-D", str(root / "pg"), "stop",
                                    "-m", "fast", "-w"], capture_output=True, timeout=20)
                    if postgres.poll() is None:
                        postgres.terminate()

    def exercise(self, dsn, q_url, root, tokenizer):
        settings = Settings(dsn=dsn, admin_token=token_hex(24), storage=root / "sources",
                            gateway=SimpleNamespace(base_url="https://fixture.invalid/v1", embedding_model="bge-m3"),
                            tokenizer_path=str(tokenizer), qdrant_url=q_url, qdrant_collection="fixture_passages")
        store = Store(settings)
        try:
            store.migrate()
            store.migrate()
            version = store.upload("fixture.txt", b"Exercise RR-123 was held in Raipur.",
                                   "Fixture", "flood", "Fixture authority")
            store.process(store.claim(), FixtureProvider())
            vector = FixtureProvider().embed(["question"])[0]
            self.assertEqual(store.candidates("RR-123", vector), ([], [], []))
            self.assertTrue(store.transition(version, "approve"))
            old = store.candidates("RR-123", vector)[0]
            self.assertEqual(len(old), 1)
            self.assertTrue(store.transition(version, "reindex"))

            class Fails:
                def embed(self, texts):
                    raise RuntimeError("fixture failure")

            store.process(store.claim(), Fails())
            self.assertEqual(store.candidates("RR-123", vector)[0], old)
            self.assertTrue(store.transition(version, "reindex"))
            store.process(store.claim(), FixtureProvider())
            renewed = store.candidates("RR-123", vector)[0]
            self.assertEqual(len(renewed), 1)
            self.assertNotEqual(renewed[0]["id"], old[0]["id"])
            from disaster_app.web import create_app

            browser = create_app(settings, store, FixtureProvider()).test_client()
            response = browser.post("/api/chat", json={"question": "Where was exercise RR-123?"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], "answered")
            self.assertIn("Raipur", response.json["answer"])
            source_response = browser.get(response.json["sources"][0]["url"])
            try:
                self.assertEqual(source_response.status_code, 200)
                self.assertIn(b"Raipur", source_response.get_data())
            finally:
                source_response.close()
            self.assertTrue(store.transition(version, "withdraw"))
            self.assertEqual(store.candidates("RR-123", vector), ([], [], []))
            self.assertEqual(browser.get(response.json["sources"][0]["url"]).status_code, 404)
        finally:
            store.pool.close()
            store.vectors.client.close()
