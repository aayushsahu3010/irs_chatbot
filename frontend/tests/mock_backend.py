"""Local deterministic test server for Playwright UI, cross-origin widget, and security tests."""

import http.server
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from disaster_app.web import create_app


DOC_FLOOD_ID = uuid4()
VER_FLOOD_ID = uuid4()
DOC_SNAKE_ID = uuid4()
VER_SNAKE_ID = uuid4()


class FakeCursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        if "disaster_schema_migrations" in sql:
            return FakeCursor((1,))
        return FakeCursor(None)


class FakePool:
    def connection(self):
        return FakeConn()


class FakeVectors:
    def check(self):
        return True


class FakeStore:
    def __init__(self, storage_dir: Path):
        self.settings = SimpleNamespace(emergency_text="", storage=storage_dir)
        self.pool = FakePool()
        self.vectors = FakeVectors()
        self._convs = {}
        self._messages = {}

        # Create real sample source files so /sources/<version_id> downloads cleanly
        (storage_dir / str(VER_FLOOD_ID)).write_bytes(
            b"Chhattisgarh State Disaster Management Authority\n"
            b"Flood Preparedness SOP - Page 4\n"
            b"1. Move families and livestock to elevated shelters before water rises.\n"
            b"2. Store safe drinking water, dry rations, torch, and essential medicines.\n"
        )
        (storage_dir / str(VER_SNAKE_ID)).write_bytes(
            b"Chhattisgarh Health & SDMA Snakebite Prevention Guide\n"
            b"Keep surroundings clear of tall grass and use a torch at night.\n"
        )

    def catalog(self, admin=False):
        return [
            {
                "document_id": str(DOC_FLOOD_ID),
                "title": "CG Flood Preparedness & Response SOP",
                "hazard": "flood",
                "authority": "Chhattisgarh SDMA",
                "id": str(VER_FLOOD_ID),
                "state": "approved",
                "filename": "cg-flood-sop.txt",
                "language": "en",
                "job_state": "done",
                "error_code": None,
            },
            {
                "document_id": str(DOC_SNAKE_ID),
                "title": "Snakebite Prevention Awareness Guide",
                "hazard": "snakebite",
                "authority": "CG Health & SDMA",
                "id": str(VER_SNAKE_ID),
                "state": "approved",
                "filename": "snakebite-guide.txt",
                "language": "en",
                "job_state": "done",
                "error_code": None,
            },
        ]

    def review(self, version):
        return [
            {
                "page": 4,
                "section": "Section 2.1 · Shelter Readiness",
                "kind": "text",
                "original_text": "Move families and livestock to elevated shelters before water rises.",
            }
        ]

    def ingestion_status(self):
        return {
            "jobs": [{"state": "completed", "count": 2}],
            "versions": [{"state": "approved", "count": 2}],
            "passages": 14,
            "recent": [],
        }

    def reconcile_incoming(self, authority=None):
        return {"scanned": 2, "queued": 0, "updated": 0, "skipped": 2, "quarantined": 0}

    def retry_failed(self, version_id=None):
        return 0

    def blob_path(self, version_id):
        return self.settings.storage / str(version_id)

    def source(self, version, admin=False):
        if version == VER_FLOOD_ID:
            return {"filename": "cg-flood-sop.txt"}
        if version == VER_SNAKE_ID:
            return {"filename": "snakebite-guide.txt"}
        return None

    def conversations(self, owner):
        rows = []
        for cid, meta in self._convs.items():
            if meta["owner"] == owner:
                msgs = self._messages.get(cid, [])
                title = msgs[0]["question"] if msgs else None
                rows.append({"id": str(cid), "updated_at": "2026-12-10T09:00:00Z", "title": title})
        return rows[::-1]

    def new_conversation(self, owner):
        cid = uuid4()
        self._convs[cid] = {"owner": owner}
        self._messages[cid] = []
        return cid

    def history(self, owner, identifier):
        meta = self._convs.get(identifier)
        if not meta or meta["owner"] != owner:
            return None
        return list(self._messages.get(identifier, []))

    def save_message(self, owner, identifier, question, response):
        meta = self._convs.get(identifier)
        if not meta or meta["owner"] != owner:
            return False
        self._messages[identifier].append({"question": question, "response": response})
        return True

    def delete_conversation(self, owner, identifier):
        meta = self._convs.get(identifier)
        if not meta or meta["owner"] != owner:
            return False
        del self._convs[identifier]
        self._messages.pop(identifier, None)
        return True

    def candidates(self, query, vector, hazard=None, document_id=None, include_pending=False):
        row_flood = {
            "id": 101,
            "document_id": DOC_FLOOD_ID,
            "version_id": VER_FLOOD_ID,
            "original_text": (
                "| District | Relief Shelters | Boats Ready | Emergency Kits |\n"
                "|---|---|---|---|\n"
                "| Raipur | 18 | 12 | 450 |\n"
                "| Bilaspur | 22 | 15 | 520 |\n"
                "| Bastar | 14 | 10 | 380 |"
            ),
            "kind": "table",
            "title": "CG Flood Preparedness & Response SOP",
            "authority": "Chhattisgarh SDMA",
            "page": 4,
            "section": "Section 2.1 · Shelter Readiness",
            "published_on": "2026-06-01",
            "effective_on": "2026-06-15",
        }
        if hazard == "cold-wave":
            return ([], [], [])
        if "table" not in query.lower():
            row_flood["kind"] = "text"
            row_flood["original_text"] = (
                "Move families and livestock to elevated shelters before water rises.\n\n"
                "स्वीकृत एसओपी के अनुसार बाढ़ से पहले सुरक्षित ऊँचे स्थानों की पहचान करें।"
            )
        return ([row_flood], [], [])


class FakeProvider:
    def models(self):
        return ["bge-m3", "qwen3-vl-32b-instruct"]

    def embed(self, texts):
        return [[0.01] * 1024 for _ in texts]

    def chat(self, messages, **kwargs):
        passages = json.loads(messages[-1]["content"])["passages"]
        return json.dumps({"evidence": [{"id": row["id"], "quote": row["text"]} for row in passages[:1]]})


class CrossOriginHostHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        html = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>External Partner Portal</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 24px; background: #FFF7ED; }
    button { background: #9333EA !important; color: #fff !important; border-radius: 0 !important; }
    .ext-floating { position: fixed; right: 20px; bottom: 100px; background: #166534; color: #fff; padding: 8px 12px; }
  </style>
</head>
<body>
  <h1>External Government Portal (Cross-Origin Host)</h1>
  <p>This page is served from a separate origin and embeds the chatbot from port 5055.</p>
  <button id="host-btn" type="button">Host Action Button</button>
  <div class="ext-floating">External Notice</div>
  <script
    src="http://127.0.0.1:5055/widget.js"
    data-title="CG Disaster Sahayak"
    data-theme="#114A9B"
    data-language="auto"
    data-position="bottom-right"
    defer>
  </script>
</body>
</html>"""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def main():
    with tempfile.TemporaryDirectory() as tmp:
        storage_dir = Path(tmp)
        settings = SimpleNamespace(
            admin_token="test-admin-token-with-at-least-32-chars",
            max_upload=1024 * 1024,
            development=True,
            conversation_days=7,
            widget_origins=("http://localhost:4173", "http://127.0.0.1:4173"),
            rate_limit_per_minute=100,
            storage=storage_dir,
            emergency_text="",
        )
        app = create_app(settings, FakeStore(storage_dir), FakeProvider())

        ext_server = http.server.ThreadingHTTPServer(("127.0.0.1", 4173), CrossOriginHostHandler)
        ext_thread = threading.Thread(target=ext_server.serve_forever, daemon=True)
        ext_thread.start()

        app.run(host="127.0.0.1", port=5055, threaded=True)


if __name__ == "__main__":
    main()
