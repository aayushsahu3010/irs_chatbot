"""Opt-in integration test against fresh native PostgreSQL."""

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
from psycopg import OperationalError, connect

from disaster_app.config import Settings
from disaster_app.storage import Store


PG_BIN = os.getenv("DISASTER_TEST_PG_BIN")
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


@unittest.skipUnless(PG_BIN and TOKENIZER, "native service paths are not configured")
class NativeServicesTests(unittest.TestCase):
    def test_ingest_review_publish_search_and_reindex(self):
        with tempfile.TemporaryDirectory(prefix="disaster-native-") as folder:
            root = Path(folder)
            pg = Path(PG_BIN).resolve()
            tokenizer = Path(TOKENIZER).resolve()
            password = token_hex(24)
            secret = root / "pg-password"
            secret.write_text(password + "\n", encoding="ascii")
            subprocess.run([str(pg / "initdb.exe"), "-D", str(root / "pg"),
                            "--username=disaster_fixture", "--auth=scram-sha-256",
                            "--pwfile=" + str(secret), "--encoding=UTF8", "--locale=C"],
                           capture_output=True, check=True, timeout=60)
            secret.unlink()
            pg_port = free_port()
            dsn = f"postgresql://disaster_fixture:{password}@127.0.0.1:{pg_port}/postgres"

            def pg_ready():
                try:
                    with connect(dsn, connect_timeout=1):
                        return True
                except (OSError, OperationalError):
                    return False

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            with subprocess.Popen([str(pg / "postgres.exe"), "-D", str(root / "pg"),
                                   "-h", "127.0.0.1", "-p", str(pg_port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=flags) as postgres:
                try:
                    wait_for(pg_ready)
                    self.exercise(dsn, root, tokenizer)
                finally:
                    subprocess.run([str(pg / "pg_ctl.exe"), "-D", str(root / "pg"), "stop",
                                    "-m", "fast", "-w"], capture_output=True, timeout=20)
                    if postgres.poll() is None:
                        postgres.terminate()

    def exercise(self, dsn, root, tokenizer):
        settings = Settings(dsn=dsn, admin_token=token_hex(24), storage=root / "sources",
                            gateway=SimpleNamespace(base_url="https://fixture.invalid/v1", embedding_model="bge-m3"),
                            tokenizer_path=str(tokenizer))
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

    def test_centralized_kb_and_incremental_acceptance(self):
        if not PG_BIN or not TOKENIZER:
            self.skipTest("native service paths are not configured")
        with tempfile.TemporaryDirectory(prefix="disaster-accept-") as folder:
            root = Path(folder)
            pg = Path(PG_BIN).resolve()
            tokenizer = Path(TOKENIZER).resolve()
            password = token_hex(24)
            secret = root / "pg-password"
            secret.write_text(password + "\n", encoding="ascii")
            subprocess.run([str(pg / "initdb.exe"), "-D", str(root / "pg"),
                            "--username=disaster_fixture", "--auth=scram-sha-256",
                            "--pwfile=" + str(secret), "--encoding=UTF8", "--locale=C"],
                           capture_output=True, check=True, timeout=60)
            secret.unlink()
            pg_port = free_port()
            dsn = f"postgresql://disaster_fixture:{password}@127.0.0.1:{pg_port}/postgres"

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
                    self._run_acceptance(dsn, root, tokenizer)
                finally:
                    subprocess.run([str(pg / "pg_ctl.exe"), "-D", str(root / "pg"), "stop",
                                    "-m", "fast", "-w"], capture_output=True, timeout=20)
                    if postgres.poll() is None:
                        postgres.terminate()

    def _run_acceptance(self, dsn, root, tokenizer):
        from disaster_app.web import create_app

        storage = root / "data"
        incoming = storage / "incoming"
        (incoming / "flood").mkdir(parents=True)
        (incoming / "flood" / "flood_sop.txt").write_text(
            "Approved Flood Preparedness SOP: Move families to elevated shelter camp Kanker-North during rising floodwaters.",
            encoding="utf-8",
        )

        admin_token = token_hex(24)
        settings = Settings(
            dsn=dsn, admin_token=admin_token, storage=storage,
            gateway=SimpleNamespace(base_url="https://fixture.invalid/v1", embedding_model="bge-m3"),
            tokenizer_path=str(tokenizer),
            development=True,
        )
        store = Store(settings)
        provider = FixtureProvider()
        try:
            store.migrate()
            # 1. Initial reconciliation discovers preloaded incoming document
            res1 = store.reconcile_incoming(settle_seconds=0)
            self.assertEqual(res1["queued"], 1)
            job = store.claim(worker_id="accept-1")
            store.process(job, provider, worker_id="accept-1")

            # Pending review document is NOT visible to citizens before approval
            app = create_app(settings, store, provider)
            client = app.test_client()
            admin_headers = {"Authorization": f"Bearer {admin_token}"}
            self.assertEqual(client.get("/api/documents").json, [])

            # Approve version via Admin API
            docs = client.get("/api/admin/documents", headers=admin_headers).json
            v1 = docs[0]["id"]
            self.assertEqual(docs[0]["state"], "pending_review")
            self.assertEqual(docs[0]["job_state"], "completed")
            self.assertEqual(client.post(f"/api/admin/documents/{v1}/approve", headers=admin_headers).status_code, 200)

            # 2. Citizen queries in English, Hindi, and Hinglish without uploading anything
            for lang, q in (
                ("en", "What does the flood SOP say about Kanker-North?"),
                ("hi", "बाढ़ के दौरान Kanker-North आश्रय के बारे में क्या कहा गया है?"),
                ("hinglish", "Baadh mein Kanker-North shelter ke baare mein kya likha hai?"),
            ):
                r = client.post("/api/chat", json={"question": q, "language": lang, "hazard": "flood"})
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json["status"], "answered")
                self.assertIn("Kanker-North", r.json["answer"])
                self.assertTrue(len(r.json["sources"]) >= 1)

            # 3. Add a new document containing previously unavailable info -> automatic detection
            (incoming / "lightning").mkdir(parents=True)
            (incoming / "lightning" / "vajrapat_guide.txt").write_text(
                "Lightning Shelter Advisory ZR-909: Unplug antennas and remain inside concrete shelter buildings.",
                encoding="utf-8",
            )
            res2 = client.post("/api/admin/reconcile", headers=admin_headers, json={}).json
            self.assertEqual(res2["queued"], 1)
            self.assertEqual(res2["skipped"], 1)
            store.process(store.claim(worker_id="accept-1"), provider, worker_id="accept-1")

            # Pending doc testable in Admin Reviewer Console, hidden from public citizen API
            admin_test = client.post("/api/admin/test-chat", headers=admin_headers,
                                     json={"question": "ZR-909", "include_pending": True})
            self.assertEqual(admin_test.status_code, 200)
            self.assertIn("ZR-909", admin_test.json["answer"])
            before_approve = client.post("/api/chat", json={"question": "ZR-909", "hazard": "lightning"})
            self.assertEqual(before_approve.json["status"], "insufficient_evidence")

            # Approve new doc -> immediately searchable by citizens with no restart
            v2 = [d for d in client.get("/api/admin/documents", headers=admin_headers).json if d["hazard"] == "lightning"][0]["id"]
            self.assertEqual(client.post(f"/api/admin/documents/{v2}/approve", headers=admin_headers).status_code, 200)
            after_approve = client.post("/api/chat", json={"question": "ZR-909", "hazard": "lightning"})
            self.assertEqual(after_approve.json["status"], "answered")
            self.assertIn("ZR-909", after_approve.json["answer"])

            # 4. Replace existing document -> old remains searchable until new is approved
            (incoming / "flood" / "flood_sop.txt").write_text(
                "Updated Flood SOP v2: Relocate to elevated shelter camp Kanker-Ridge-V2.",
                encoding="utf-8",
            )
            res3 = store.reconcile_incoming(settle_seconds=0)
            self.assertEqual(res3["updated"], 1)
            store.process(store.claim(worker_id="accept-1"), provider, worker_id="accept-1")
            # Old still live before approval
            still_old = client.post("/api/chat", json={"question": "Kanker-North", "hazard": "flood"})
            self.assertIn("Kanker-North", still_old.json["answer"])

            # Approve replacement -> v1 archived, v2 active
            flood_versions = [d for d in client.get("/api/admin/documents", headers=admin_headers).json if d["hazard"] == "flood"]
            v_new = [d["id"] for d in flood_versions if d["state"] == "pending_review"][0]
            self.assertEqual(client.post(f"/api/admin/documents/{v_new}/approve", headers=admin_headers).status_code, 200)
            self.assertTrue((storage / "archive" / f"{v1}.json").is_file())
            now_new = client.post("/api/chat", json={"question": "Kanker-Ridge-V2", "hazard": "flood"})
            self.assertIn("Kanker-Ridge-V2", now_new.json["answer"])

            # 5. Simulate interrupted job recovery on worker restart
            (incoming / "heat_wave_new.txt").write_text("Heat wave advisory HW-404: Provide shaded ORS booths.", encoding="utf-8")
            store.reconcile_incoming(settle_seconds=0)
            interrupted_job = store.claim(worker_id="crashed-worker")
            store._set_job_stage(interrupted_job["version_id"], interrupted_job["attempts"], "embedding", "halfway")
            rec = store.recover(recover_interrupted=True)
            self.assertEqual(rec["requeued"], 1)
            reclaimed = store.claim(worker_id="restarted-worker")
            self.assertEqual(reclaimed["version_id"], interrupted_job["version_id"])
            store.process(reclaimed, provider, worker_id="restarted-worker")

            # 6. Withdraw lightning document -> excluded from retrieval and /sources
            self.assertEqual(client.post(f"/api/admin/documents/{v2}/withdraw", headers=admin_headers).status_code, 200)
            after_withdraw = client.post("/api/chat", json={"question": "ZR-909", "hazard": "lightning"})
            self.assertEqual(after_withdraw.json["status"], "insufficient_evidence")
            self.assertEqual(client.get(f"/sources/{v2}").status_code, 404)

            # 7. Citizens cannot access admin upload, approve, or reconcile endpoints
            self.assertEqual(client.post("/api/admin/documents").status_code, 401)
            self.assertEqual(client.post("/api/admin/reconcile").status_code, 401)
            self.assertEqual(client.post(f"/api/admin/documents/{v_new}/withdraw").status_code, 401)
        finally:
            store.pool.close()
