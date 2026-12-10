import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from disaster_app.answers import answer, fuse, synthesize, validate_selection
from disaster_app.ingestion import Block, blocks, chunks, validate
from disaster_app.language import language, normalize, resolve_followup, variants


class LanguageTests(unittest.TestCase):
    def test_three_modes_and_expansion(self):
        self.assertEqual(language("baadh se kaise bache"), "hinglish")
        self.assertEqual(language("Flood राहत"), "hi")
        self.assertEqual(language("baadh", "en"), "en")
        self.assertIn("flood", variants("baadh in २०२५")[1])
        self.assertEqual(normalize("  आदेश  १२३ "), "आदेश 123")

    def test_followup_switch_and_new_topic(self):
        self.assertEqual(resolve_followup("Give the answer in Hindi.", "What is a flood?", "auto"),
                         ("What is a flood?", "hi"))
        self.assertEqual(resolve_followup("What is a drought?", "What is a flood?", "auto"),
                         ("What is a drought?", "en"))
        self.assertIn("lightning", variants("Bijli girne par kya kare?")[1])
        self.assertEqual(variants("bijli bill"), ["bijli bill"])


class IngestionTests(unittest.TestCase):
    def test_csv_keeps_unit_and_row(self):
        row = next(blocks("report.csv", b"District,Damage (hectares)\nRaipur,32\n"))
        self.assertEqual(row.kind, "table")
        self.assertIn("Damage (hectares): 32", row.text)

    def test_docx_heading_anchor(self):
        payload = io.BytesIO()
        with ZipFile(payload, "w") as document:
            document.writestr("word/document.xml", """
              <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
                  <w:r><w:t>Flood response</w:t></w:r></w:p>
                  <w:p><w:r><w:t>Review notices annually.</w:t></w:r></w:p>
                </w:body>
              </w:document>
            """)
        self.assertEqual(list(blocks("policy.docx", payload.getvalue()))[1].section,
                         "Flood response / block 2")

    def test_chunks_keep_page_and_validate_signature(self):
        items = list(chunks([Block("word " * 600, page=7)], lambda text: len(text.split())))
        self.assertEqual([block.page for block in items], [7, 7])
        self.assertEqual(sum(len(block.text.split()) for block in items), 600)
        with self.assertRaises(ValueError):
            validate("forged.pdf", b"not a PDF")

    def test_scanned_page_uses_ocr_adapter(self):
        from PIL import Image

        with Image.new("RGB", (64, 64), "white") as picture, io.BytesIO() as output:
            picture.save(output, format="PDF")
            with patch("disaster_app.ingestion.ocr_page", return_value="Reviewed synthetic page text.") as ocr:
                pages = list(blocks("scan.pdf", output.getvalue(), "configured-ocr"))
        self.assertEqual(pages, [Block("Reviewed synthetic page text.", page=1)])
        ocr.assert_called_once()

    def test_excel_preserves_sheet_and_unit(self):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.title = "Rainfall"
        workbook.active.append(["District", "Rain (mm)"])
        workbook.active.append(["Test district", 45])
        with io.BytesIO() as output:
            workbook.save(output)
            rows = list(blocks("rain.xlsx", output.getvalue()))
        workbook.close()
        self.assertEqual(rows, [Block("Row 2 | District: Test district | Rain (mm): 45",
                                      section="Rainfall", kind="table",
                                      table_context="Columns: District | Rain (mm)")])

    def test_chunking_groups_sections_and_repeats_table_header(self):
        prose = [Block("First step.", section="Flood / block 1"),
                 Block("Second step.", section="Flood / block 2"),
                 Block("Another section.", section="Recovery / block 3")]
        rows = [Block(f"Row {i}: 20 mm", page=2, section="Rainfall", kind="table",
                      table_context="Station | Rain (mm)") for i in range(16)]
        packed = list(chunks(prose + rows, lambda text: len(text.split())))
        self.assertEqual(packed[0].section, "Flood / block 1–2")
        self.assertIn("Second step.", packed[0].text)
        self.assertEqual(packed[1].section, "Recovery / block 3")
        self.assertEqual([item.text.splitlines()[0] for item in packed[2:]], ["Station | Rain (mm)"] * 2)
        self.assertTrue(all(item.page == 2 for item in packed[2:]))


class VectorIndexTests(unittest.TestCase):
    def test_qdrant_uses_generation_filters_and_keeps_text_in_postgres(self):
        import httpx
        from disaster_app.vector_store import QdrantIndex

        generation, point = uuid4(), uuid4()
        captured = []

        def handler(request):
            body = json.loads(request.content)
            captured.append(body)
            if request.url.path.endswith("/query"):
                return httpx.Response(200, json={"result": {"points": [{"id": str(point)}]}})
            return httpx.Response(200, json={"result": {"status": "completed"}})

        index = QdrantIndex("http://127.0.0.1:6333", "fixture", transport=httpx.MockTransport(handler))
        with index.client:
            index.upsert(generation, [(point, [0.1] * 1024)])
            self.assertEqual(index.search([0.1] * 1024, [generation]), [str(point)])
            self.assertEqual(index.search([0.1] * 1024, []), [])
        self.assertEqual(captured[0]["points"][0]["payload"], {"generation": str(generation)})
        self.assertEqual(captured[1]["filter"]["must"][0]["match"]["any"], [str(generation)])


class LocalStartupTests(unittest.TestCase):
    def test_cannot_migrate_remote_or_irs_database(self):
        from disaster_app.local_start import start_local

        for dsn in ("postgresql://localhost/irs", "postgresql://db.example/disaster_kb"):
            with patch("disaster_app.local_start.connect") as connect:
                with self.assertRaisesRegex(SystemExit, "local disaster_kb"):
                    start_local(SimpleNamespace(development=True, dsn=dsn))
                connect.assert_not_called()


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.doc = uuid4()
        self.row = {"id": 1, "document_id": self.doc, "version_id": uuid4(),
                    "original_text": "Raipur | 2025 | crop damage: 32 hectares.",
                    "kind": "table", "title": "Fixture", "authority": "Fixture authority",
                    "page": 2, "section": None, "published_on": None, "effective_on": None}
        self.store = Mock()
        self.store.settings.emergency_text = ""
        self.store.candidates.return_value = ([self.row], [self.row])
        self.provider = Mock()
        self.provider.embed.side_effect = lambda texts: [[0.0] * 1024 for _ in texts]

    def test_citation_validates_quote_and_scope(self):
        same = json.dumps({"evidence": [{"id": 1, "quote": self.row["original_text"]}]})
        fabricated = same.replace("32 hectares", "32 households")
        self.assertTrue(validate_selection(same, [self.row], [self.doc]))
        self.assertFalse(validate_selection(fabricated, [self.row], [self.doc]))
        self.assertFalse(validate_selection(same, [self.row], [uuid4()]))
        self.assertFalse(validate_selection(same, [], []))
        self.assertEqual(len(fuse([[self.row], [self.row]])), 1)
        self.provider.chat.return_value = same
        result = answer(self.store, self.provider, "What is the verified crop damage?", "en", None, [])
        self.assertIn("32 hectares", result["answer"])
        self.assertTrue(result["sources"][0]["url"].endswith("#page=2"))

    def test_emergency_and_live_alert_bypass_generation(self):
        for question in ("I am trapped", "Is there a current alert?"):
            result = answer(self.store, self.provider, question, "en", None, [])
            self.assertEqual(result["sources"], [])
        self.provider.embed.assert_not_called()
        self.provider.chat.assert_not_called()

    def test_localized_summary_needs_review_and_cannot_add_figures(self):
        sources = [{"number": 1, "excerpt": "The training exercise was held in Raipur."}]
        self.provider.chat.side_effect = [
            json.dumps({"answer": "Training exercise Raipur mein hui thi. [1]"}),
            json.dumps({"supported": True}),
        ]
        self.assertIn("mein", synthesize(self.provider, "Kahan hui?", "hinglish", sources))
        self.provider.chat.side_effect = [json.dumps({"answer": "100 people attended. [1]"})]
        self.assertIsNone(synthesize(self.provider, "Who attended?", "en", sources))
        self.provider.chat.side_effect = [
            json.dumps({"answer": "The exercise was held in Bilaspur. [1]"}),
            json.dumps({"supported": False}),
        ]
        self.assertIsNone(synthesize(self.provider, "Where?", "en", sources))


class WebTests(unittest.TestCase):
    def test_route_authorization_and_errors(self):
        from disaster_app.web import create_app

        settings = SimpleNamespace(admin_token="example-test-only", max_upload=65536)
        client = create_app(settings, Mock(), Mock()).test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/api/admin/documents").status_code, 401)
        self.assertEqual(client.post("/api/chat", json={"question": "", "language": "en"}).status_code, 400)
        self.assertEqual(client.post("/api/feedback", json={"rating": True}).status_code, 400)

    def test_conversations_are_session_scoped_and_reject_cross_site_writes(self):
        from disaster_app.web import create_app

        store = Mock()
        owners = {}
        identifier = uuid4()
        store.new_conversation.side_effect = lambda owner: owners.setdefault(owner, identifier)
        store.history.side_effect = lambda owner, key: [] if owners.get(owner) == key else None
        app = create_app(SimpleNamespace(admin_token="example-test-only", max_upload=65536,
                                        development=True), store, Mock())
        one, two = app.test_client(), app.test_client()
        self.assertEqual(one.post("/api/conversations").status_code, 403)
        headers = {"X-Disaster-Request": "1"}
        self.assertEqual(one.post("/api/conversations", headers=headers).status_code, 201)
        self.assertEqual(one.get(f"/api/conversations/{identifier}").status_code, 200)
        self.assertEqual(two.get(f"/api/conversations/{identifier}").status_code, 404)
        self.assertEqual(one.delete(f"/api/conversations/{identifier}", headers={
            **headers, "Sec-Fetch-Site": "cross-site",
        }).status_code, 403)

    def test_provider_failure_is_a_service_error(self):
        from disaster_app.web import create_app
        from rackroom_integration.rackroom import GatewayError

        settings = SimpleNamespace(admin_token="example-test-only", max_upload=65536)
        provider = Mock()
        provider.embed.side_effect = GatewayError("private diagnostic")
        client = create_app(settings, Mock(), provider).test_client()
        result = client.post("/api/chat", json={"question": "What is a flood?"})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json["status"], "service_unavailable")
        self.assertNotIn("private diagnostic", result.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
